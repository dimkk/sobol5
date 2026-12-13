import { randomUUID } from "node:crypto";
import { parseSobolOutput, type SobolInput } from "@t3tools/contracts/sobol-office";
import { remainingDelegatedAttempts } from "./delegation.ts";
import { keyOf, rows, type Program, type Scope, OfficeFault } from "./officeAuthority.ts";
import { officeAccounts } from "./officeBudget.ts";
import { localProducerWorkspace } from "./officeOwnerAllowance.ts";
import { officeRepairEvidence } from "./officeRepairEvidence.ts";
import { historicalOrgGraph, pausedOrgMembers } from "./orgTime.ts";

export function eligibleReturn(mode: string, owner: boolean, channel: string, scope: Scope, verdict: string) {
  return mode === "ACTIVE" && owner && channel === "office" && scope.extent === "subtree" &&
    scope.rootId === null && verdict === "rejected";
}

// Called only on the first successful insertion of the signed verdict, inside
// the canonical transaction. A replay returns its original receipt upstream.
// The reviewer never supplies a control identity or a replacement model.
export function* queueFirstReturn(
  scope: Scope, order: string, marker: string, policyRevision: number,
  command: (op: "scope.pause" | "scope.resume", input: SobolInput<"scope.pause">) => Program<unknown>,
): Program<string | null> {
  const g = yield* historicalOrgGraph(scope.branchId);
  const key = keyOf(g,order);
  if (!key || pausedOrgMembers(g).has(key) ||
      !officeAccounts(g).some(a => a.subject === key && a.loopbackOnly)) return null;
  const [prior] = yield* rows(`SELECT j.thread,j.model_id,b.generation
    FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
    JOIN sobol_control_branches b ON b.branch=a.branch
    WHERE a.branch=? AND j.order_id=? AND j.settled=1 AND j.sealed_tree IS NOT NULL
      AND j.usage_problem IS NULL AND j.repair_marker IS NULL AND b.creator='installation-owner'
      AND NOT EXISTS (SELECT 1 FROM sobol_control_native_orders r WHERE r.order_id=j.order_id
        AND r.repair_marker IS NOT NULL)
      AND NOT EXISTS (SELECT 1 FROM sobol_control_activations c LEFT JOIN sobol_control_native_orders n ON n.activation=c.id
        WHERE c.branch=a.branch AND (c.status='preparing' OR (c.status IN ('ready','running') AND
          (n.settled=0 OR n.usage_problem IS NOT NULL OR n.sealed_tree IS NULL))))
    ORDER BY j.rowid DESC LIMIT 1`,g.branch,order);
  if (!prior || !(yield* localProducerWorkspace(order,String(prior.thread))) ||
      ((yield* remainingDelegatedAttempts(order)) ?? 0) < 1 ||
      (yield* officeRepairEvidence(g,key,String(prior.thread)))?.marker !== marker) return null;

  // Pause only the exact, already settled producer. Never release a user
  // fence or cancel another job. Discard both transitions on admission denial.
  const target = {...scope,rootId:order,extent:"self" as const};
  const activationGeneration = Number(prior.generation);
  const paused = parseSobolOutput("scope.pause",yield* command("scope.pause",{
    scope:target, requestId:randomUUID(), expected:{branchRevision:g.at,policyRevision,activationGeneration},
    args:{reason:"Retain the independently rejected result for a single local correction."},
  }));
  if (paused.status !== "succeeded" || paused.branchRevision <= g.at)
    throw new OfficeFault("PAUSED","Correction could not acquire an isolated pause.");
  const launched = parseSobolOutput("scope.resume",yield* command("scope.resume",{
    scope:target, requestId:randomUUID(), expected:{branchRevision:paused.branchRevision,policyRevision,activationGeneration:activationGeneration+1},
    args:{reason:"Return the signed defect to the bounded producer for independent recheck."},
  }));
  if (launched.status !== "accepted") throw new OfficeFault("FORBIDDEN","Correction was not admitted.");
  const [queued] = yield* rows(`SELECT 1 FROM sobol_control_native_orders
    WHERE activation=? AND order_id=? AND previous_thread=? AND repair_marker=? AND model_id=?`,
    launched.operationId,order,String(prior.thread),marker,String(prior.model_id));
  if (!queued) throw new OfficeFault("EVIDENCE_INVALID","Correction binding changed.");
  return launched.operationId;
}
