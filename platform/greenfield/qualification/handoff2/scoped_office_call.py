"""Drive one frozen Office operation using its original, stock OpenCode MCP registration."""
import hashlib
import json

from handoff_host import canonical


# Values are supplied separately as JSON. No fixture value becomes executable source.
SCOPED_DISPATCH = r'''
const names = input.fresh ? ["sobol_capabilities_get", input.tool] : [input.tool];
let group;
for (const name of names) {
  const paths = (await search(name)).items.map(item => item.path);
  const matches = paths.filter(path => path.endsWith("]." + name));
  if (matches.length !== 1) throw Error("Ambiguous or missing native Office method");
  const match = matches[0].match(/^tools\["(t3-code-[a-z0-9-]+)"\]\./);
  if (!match || (group !== undefined && group !== match[1])) throw Error("Different MCP registrations");
  group = match[1];
}
function wire(value, query) {
  if (typeof value === "string") {
    try { return wire(JSON.parse(value), query); } catch { return undefined; }
  }
  if (!value || typeof value !== "object") return undefined;
  if (query && value.readPoint && value.coverage && value.data) return value;
  if (!query && value.schemaVersion === "sobol.office-mcp.v1" && value.requestId && value.operationId && value.audit) return value;
  for (const child of Object.values(value)) {
    const found = wire(child, query);
    if (found) return found;
  }
}
const cmd = input.payload;
if (input.fresh) {
  const guard = input.guard;
  if (guard.organizationId !== cmd.scope.organizationId || guard.branchId !== cmd.scope.branchId)
    throw Error("Cross-branch revision source");
  const q = {scope: guard, readPoint: {mode: "live"}, args: {}};
  const value = wire(await tools[group].sobol_capabilities_get(q), true);
  if (!value || value.data.schemaVersion !== "sobol.office-mcp.v1" || value.readPoint.branchId !== guard.branchId ||
      !Number.isSafeInteger(value.readPoint.branchRevision) ||
      value.readPoint.branchRevision < cmd.expected.branchRevision ||
      value.data.policyRevision !== cmd.expected.policyRevision) throw Error("Changed native precondition");
  cmd.expected = {...cmd.expected, branchRevision: value.readPoint.branchRevision};
}
'''

SCOPED_CALL = SCOPED_DISPATCH + r'''const value = wire(await tools[group][input.tool](cmd), input.query);
if (!value) throw Error("No native application result");
return value;
'''


# Reuse the same registration and actual method for both sides of the binding transition.
BOUND_READ = SCOPED_DISPATCH + r'''function denialCode(value) {
  function keys(item, names) {
    return item && typeof item === "object" && !Array.isArray(item) &&
      Object.keys(item).length === names.length && names.every(name => Object.keys(item).includes(name));
  }
  if (typeof value === "string") {
    for (const code of ["FORBIDDEN", "BINDING_STALE"]) {
      if (value === code || value === "MCP error -32602: " + code) return code;
    }
    try { return denialCode(JSON.parse(value)); } catch { return undefined; }
  }
  if (Array.isArray(value) && value.length === 1 && keys(value[0], ["type", "text"]) &&
      value[0].type === "text" && typeof value[0].text === "string") return denialCode(value[0].text);
  if (keys(value, ["code", "message"]) && value.code === -32602 &&
      ["FORBIDDEN", "BINDING_STALE"].includes(value.message)) return value.message;
  if (keys(value, ["error"])) return denialCode(value.error);
  if (keys(value, ["schemaVersion", "error", "nextAction"]) && value.schemaVersion === "sobol.office-mcp.v1" &&
      value.nextAction === null && keys(value.error, ["code", "detail", "retryable", "current", "evidenceRef"])) {
    const e = value.error;
    if (e.retryable !== false || e.current !== null || e.evidenceRef !== null) return undefined;
    if (e.code === "FORBIDDEN" && e.detail === "Permission is unavailable.") return e.code;
    if (e.code === "BINDING_STALE" && e.detail === "No current native provider binding.") return e.code;
  }
  if (keys(value, ["content", "isError"]) && value.isError === true) return denialCode(value.content);
  if (keys(value, ["content", "structuredContent", "isError"]) && value.isError === true) {
    const code = denialCode(value.structuredContent);
    return code && code === denialCode(value.content) ? code : undefined;
  }
}
function refusal(code) {
  return {schema: "sobol.h2.bound-query-refusal.v1", code};
}
let raw;
try {
  raw = await tools[group][input.tool](cmd);
} catch (error) {
  // A native transport rejection can be surfaced as an Error instead of a returned value.
  const plain = error instanceof Error && Object.keys(error).length === 0 &&
    Object.getOwnPropertyNames(error).every(name => ["message", "stack"].includes(name));
  const code = plain && denialCode(error.message);
  if (code) return refusal(code);
  throw Error("Unclassified native Office read failure");
}
const result = wire(raw, true);
if (result) return result;
const code = denialCode(raw);
if (code) return refusal(code);
throw Error("Unclassified native Office read result");
'''


def bound_read_denial(content):
    """Only the fixed marker from the exact selected Code Mode call proves withdrawal."""
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except ValueError:
            return None
    if isinstance(content, list) and len(content) == 1:
        block = content[0]
        if (isinstance(block, dict) and set(block) == {"type", "text"}
                and block["type"] == "text" and isinstance(block["text"], str)):
            return bound_read_denial(block["text"])
    if (isinstance(content, dict) and set(content) == {"schema", "code"}
            and content["schema"] == "sobol.h2.bound-query-refusal.v1"
            and content["code"] in ("FORBIDDEN", "BINDING_STALE")):
        return content["code"]
    return None


def choose_scoped(request, operation, tool, payload, mutation, guard=None, *, bound_read=False):
    if not any(entry.get("function", {}).get("name") == "execute" for entry in request.get("tools", [])):
        raise AssertionError("stock MCP Code Mode is absent from the actual model catalog")
    if not tool.startswith("sobol_"):
        raise ValueError("the installed qualifier accepts native Office operations only")
    if guard is not None and (not mutation or any(guard.get(k) != payload["scope"].get(k)
                                                  for k in ("organizationId", "branchId"))):
        raise ValueError("the conditional read must belong to the command branch")
    data = {"operation": operation, "tool": tool, "payload": payload,
            "query": not mutation, "fresh": guard is not None, "guard": guard}
    if bound_read and (operation != "entity.get" or tool != "sobol_entity_get" or mutation or guard is not None):
        raise ValueError("the bound read observer requires a native entity.get query")
    program = BOUND_READ if bound_read else SCOPED_CALL
    return {"name": "execute", "arguments": {"code": "const input=" + canonical(data).decode() + ";\n" + program}}


def applied_request(operation, request, receipt, *, fresh, thread_id):
    audit = receipt.get("audit") or {}
    seen = audit.get("expected") or {}
    prior = request["expected"]
    if (not thread_id or audit.get("actorRef") != "native:" + thread_id or
            receipt.get("schemaVersion") != "sobol.office-mcp.v1" or not receipt.get("operationId") or
            audit.get("operation") != operation or audit.get("channel") != "mcp" or
            audit.get("causationRequestId") != request["requestId"] or receipt.get("requestId") != request["requestId"]):
        raise AssertionError("different native command receipt")
    if fresh:
        if (set(seen) != set(prior) or seen.get("policyRevision") != prior.get("policyRevision") or
                seen.get("activationGeneration") != prior.get("activationGeneration") or
                type(seen.get("branchRevision")) is not int or seen["branchRevision"] < prior["branchRevision"]):
            raise AssertionError("native conditional call changed a protected precondition")
    elif seen != prior:
        raise AssertionError("replay changed the original native expected cut")
    actual = {**request, "expected": seen}
    intent = {"schemaVersion": "sobol.office-mcp.v1", "operation": operation, **actual}
    if receipt.get("intentDigest") != "sha256:" + hashlib.sha256(canonical(intent)).hexdigest():
        raise AssertionError("native receipt differs from the issued application intent")
    return actual


def failed_scoped_wire(content, operation, request_id):
    # Stock OpenCode stops the script on a typed application rejection, then appends its diagnostic.
    if not isinstance(content, str):
        return None
    lines = content.splitlines()
    if len(lines) < 3 or not any(line.startswith("Failed call: ") for line in lines[1:]):
        return None
    try:
        value = json.loads(lines[0])
    except ValueError:
        return None
    if (not isinstance(value, dict) or value.get("schemaVersion") != "sobol.office-mcp.v1" or
            value.get("requestId") != request_id or value.get("status") != "rejected" or
            (value.get("audit") or {}).get("operation") != operation):
        return None
    return value
