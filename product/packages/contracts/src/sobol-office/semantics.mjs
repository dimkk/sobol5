import { canonical, invalid, SobolContractError } from "./json.ts";
const equal = (a, b) => canonical(a) === canonical(b);
const fail = (code, message) => { throw new SobolContractError(code, message); };
export function matchPoint(point, scope) {
  if (point.mode !== "live" && point.branchId !== scope.branchId) fail("READ_POINT_MISMATCH", "Read point belongs to a different branch");
}
export function checkRequest({ operation, input }) {
  const { scope, args, readPoint } = input;
  if (readPoint) matchPoint(readPoint, scope);
  switch (operation) {
    case "compare":
      for (const side of [args.left, args.right]) matchPoint(side.readPoint, side.scope);
      if (!equal(scope, args.left.scope) || !equal(readPoint, args.left.readPoint)) fail("READ_POINT_MISMATCH", "Left comparison side must pin the outer scope and read point");
      break;
    case "checkpoint.create": matchPoint(args.fromReadPoint, scope); break;
    case "branch.configure":
      if (args.targetBranchId !== scope.branchId) fail("SCOPE_MISMATCH", "Target differs from scoped branch");
      break;
    case "workOrder.delegate":
      if (args.bounds.targetScope.branchId !== scope.branchId || args.bounds.targetScope.organizationId !== scope.organizationId) fail("SCOPE_MISMATCH", "Delegation crosses organization or branch");
      break;
    case "budget.allocate":
    case "budget.adjust":
      if (!equal(args.sourceScope, scope)) fail("SCOPE_MISMATCH", "Outer scope must pin budget source");
      break;
    case "result.transfer":
      matchPoint(args.source.readPoint, args.source.scope);
      if (args.source.scope.branchId === scope.branchId) invalid("Transfer requires distinct branches");
      break;
    case "state.restore":
      if (args.expectedManifestDigest !== args.manifestRef.digest) fail("MANIFEST_INVALID", "Digest differs from manifest reference");
      break;
    case "plan.set":
      for (const step of args.steps) if (step.text.length > 350 || step.verify.length > 350) invalid("Native step exceeds 350 UTF-16 code units");
      break;
  }
}

export function checkEventPage(events, branchId, watermark, readSeq) {
  if (watermark > readSeq) fail("READ_POINT_MISMATCH", "Watermark exceeds snapshot");
  const transactions = new Set();
  let previous = -1;
  for (let offset = 0; offset < events.length;) {
    const first = events[offset];
    if (first.commitSeq <= previous || first.commitSeq > watermark || transactions.has(first.transactionId)) invalid("Conflicting transaction coordinates");
    transactions.add(first.transactionId);
    previous = first.commitSeq;
    for (let index = 0; index < first.transactionCount; index++) {
      const event = events[offset++];
      if (!event || event.commitSeq !== first.commitSeq || event.transactionId !== first.transactionId || event.transactionIndex !== index || event.transactionCount !== first.transactionCount) invalid("Incomplete projected transaction");
      if (event.branchId !== branchId) fail("SCOPE_MISMATCH", "Event belongs to another branch");
    }
  }
}
function checkMetrics(value) {
  if (!value || typeof value !== "object") return;
  if ("measuredThroughCommitSeq" in value && value.coverage === "unavailable" && ["spent", "reserved", "tokens", "elapsedMs"].some(k => value[k] !== null)) invalid("Unavailable metrics must be null");
  Object.values(value).forEach(checkMetrics);
}
function checkComparison(data) {
  for (const side of ["left", "right"]) {
    const max = data[side+"ReadPoint"].commitSeq;
    if ([data[side+"Metrics"],data[side+"IncrementalMetrics"]].some(m => m.measuredThroughCommitSeq > max)) fail("READ_POINT_MISMATCH", "Comparison exceeds the selected read point");
  }
  if (data.commonAncestorReadPoint && data.commonAncestorMetrics.measuredThroughCommitSeq > data.commonAncestorReadPoint.commitSeq) fail("READ_POINT_MISMATCH","Metrics exceed common ancestor read point");
  if (data.comparability.status !== "equivalent") {
    if (!data.comparability.reasons.length) invalid("Comparison requires explicit reasons");
    return;
  }
  const left = data.leftContext, right = data.rightContext;
  if (left.coverage !== "complete" || right.coverage !== "complete" || data.comparability.reasons.some(r => r.relation !== "equal")) invalid("Equivalent contexts require complete matching provenance");
  for (const key of ["workloadRef","criteriaRef","modelRef","runtimeRef","strategyRef"]) if (!left[key] || !equal(left[key],right[key])) invalid("Missing or different provenance");
}
export function checkResponse({ operation, output }) {
  checkMetrics(output);
  if (!("data" in output)) return;
  if (output.page && output.page.hasMore !== (output.page.nextCursor !== null)) invalid("Cursor and hasMore disagree");
  const data = output.data;
  if (operation === "events.read") {
    if (data.headCommitSeq < data.deliveredThroughCommitSeq) invalid("Head precedes watermark");
    checkEventPage(data.events, output.readPoint.branchId, data.deliveredThroughCommitSeq, output.readPoint.commitSeq);
  }
  if (operation === "operation.get" && data.receipt.commitSeq > output.readPoint.commitSeq) fail("READ_POINT_MISMATCH", "Receipt exceeds snapshot");
  if (operation === "compare") checkComparison(data);
}
