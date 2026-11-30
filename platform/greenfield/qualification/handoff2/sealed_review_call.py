"""Submit one sealed acceptance decision through the finalizer's write-only native role."""
import json

from handoff_host import canonical
from scoped_office_call import applied_request


SEALED_RECORD = r'''
const methods = (await search("sobol_acceptance_record")).items.flatMap(item => {
  const match = item.path.match(/^tools\["(t3-code-[a-z0-9-]+)"\]\.sobol_acceptance_record$/);
  return match ? [match[1]] : [];
});
if (methods.length !== 1) throw Error("Missing or ambiguous native acceptance.record");
function unwrap(value) {
  if (typeof value === "string") {
    try { return unwrap(JSON.parse(value)); } catch {}
    // Stock exposes a failed MCP tool as an Error. Its message may wrap the JSON
    // receipt in fault text. Accept only a complete JSON value inside the frame.
    const start = value.indexOf("{"), end = value.lastIndexOf("}");
    if (start >= 0 && end > start && (start > 0 || end !== value.length - 1)) {
      try { return unwrap(JSON.parse(value.slice(start, end + 1))); } catch {}
    }
    return undefined;
  }
  if (!value || typeof value !== "object") return undefined;
  if (value.schemaVersion === "sobol.office-mcp.v1" && value.operationId && value.audit) return value;
  for (const child of Object.values(value)) {
    const signed = unwrap(child);
    if (signed) return signed;
  }
}
function sameCut(a, b) {
  return a && b && Object.keys(a).length === 3 && Object.keys(b).length === 3 &&
    a.branchRevision === b.branchRevision && a.policyRevision === b.policyRevision &&
    a.activationGeneration === b.activationGeneration;
}
async function submit(command) {
  let value;
  try { value = unwrap(await tools[methods[0]].sobol_acceptance_record(command)); }
  catch (error) { value = unwrap(error.message); }
  if (!value || value.requestId !== command.requestId || value.audit.operation !== "acceptance.record" ||
      value.audit.actorRef !== input.actor || value.audit.channel !== "mcp" ||
      value.audit.causationRequestId !== command.requestId || !sameCut(value.audit.expected, command.expected))
    throw Error("Unbound native acceptance.record reply");
  return value;
}
const initial = await submit(input.command);
let retry = null;
if (initial.status === "rejected" && initial.error?.code === "STALE_REVISION") {
  const current = initial.error.current;
  const previous = input.command.expected;
  if (initial.resultRef === null && initial.phase === null && initial.nextAction === null &&
      sameCut(current, initial.audit.actual) && Number.isSafeInteger(current.branchRevision) &&
      current.branchRevision > previous.branchRevision && current.policyRevision === previous.policyRevision &&
      current.activationGeneration === previous.activationGeneration) {
    retry = await submit({...input.command, requestId: input.retryId,
      expected: {...previous, branchRevision: current.branchRevision}});
  }
}
return {schema: "sobol.h2.sealed-review-call.v1", initial, retry};
'''


def select_review(model_request, command, retry_id, thread_id):
    if not any(t.get("function", {}).get("name") == "execute" for t in model_request.get("tools", [])):
        raise AssertionError("sealed reviewer has no stock MCP Code Mode tool")
    if set(command.get("args", {})) != {
        "producerWorkOrderId", "reviewWorkOrderId", "criteriaRef", "artifactRef", "signedEvidenceRef", "verdict"
    } or not thread_id or not retry_id or retry_id == command["requestId"]:
        raise ValueError("sealed reviewer requires one signed decision and two distinct native request identities")
    data = {"command": command, "retryId": retry_id, "actor": "native:" + thread_id}
    return {"name": "execute", "arguments": {"code": "const input=" + canonical(data).decode() + ";\n" + SEALED_RECORD}}


def review_response(content, command, retry_id, thread_id):
    if not isinstance(content, str):
        raise AssertionError("missing original stock tool-result bytes")
    output = json.loads(content)
    if not isinstance(output, dict) or set(output) != {"schema", "initial", "retry"} or output["schema"] != "sobol.h2.sealed-review-call.v1":
        raise AssertionError("missing native sealed decision results")
    initial = output["initial"]
    applied_request("acceptance.record", command, initial, fresh=False, thread_id=thread_id)
    if initial.get("schemaVersion") != "sobol.office-mcp.v1" or not initial.get("operationId"):
        raise AssertionError("missing canonical acceptance.record receipt")
    retry = output["retry"]
    if retry is None:
        return command, initial, []
    prior = command["expected"]
    current = (initial.get("error") or {}).get("current")
    if (initial.get("status") != "rejected" or initial["error"]["code"] != "STALE_REVISION" or
            any(k not in initial or initial[k] is not None for k in ("resultRef", "phase", "nextAction")) or
            not isinstance(current, dict) or set(current) != {"branchRevision", "policyRevision", "activationGeneration"} or
            current != initial["audit"].get("actual") or type(current["branchRevision"]) is not int or
            current["branchRevision"] <= prior["branchRevision"] or current["policyRevision"] != prior["policyRevision"] or
            current["activationGeneration"] != prior["activationGeneration"] or not retry_id or retry_id == command["requestId"]):
        raise AssertionError("sealed retry changed the decision authority or lacks an actual advanced branch cut")
    effective = {**command, "requestId": retry_id, "expected": {**prior, "branchRevision": current["branchRevision"]}}
    applied_request("acceptance.record", effective, retry, fresh=False, thread_id=thread_id)
    if retry.get("schemaVersion") != "sobol.office-mcp.v1" or not retry.get("operationId") or retry["operationId"] == initial["operationId"]:
        raise AssertionError("missing distinct second native acceptance.record receipt")
    return effective, retry, [{"command": command, "receipt": initial}]
