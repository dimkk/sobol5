import { openCodeProductTree, isHermesInstance } from "./nativeModelSelection.ts";
import { createHash } from "node:crypto";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import { isRecord } from "./intent.ts";
import { rows } from "./officeAuthority.ts";
import { managedPlanInput, managedProducer } from "./officeNativePlan.ts";
import { execute } from "./orgRuntime.ts";
import { opaqueAttempt, planIdentifier } from "./planFormat.ts";

const sha = (text:string) => createHash("sha256").update(text).digest("hex");
const refused = { allowed:false } as const;

// The managed primary turn holds this bearer. Never accept an actor or an order ID from a tool.
export function* nativeToolAdmission(bearer:string,b:Record<string,unknown>) {
  if (!/^[0-9a-f]{64}$/.test(bearer) || !planIdentifier(b.context) || !planIdentifier(b.invocation) ||
      !planIdentifier(b.rootSession) || b.sessionID!==b.rootSession || !opaqueAttempt(b.turnAttempt) ||
      typeof b.model!=="string" || !["office.tool.check","office.tool.reserve"].includes(String(b.kind)) ||
      !isRecord(b.input) || Object.keys(b.input).length!==1) return refused;
  const target=b.tool==="shell"?b.input.command:b.input.filename;
  if (typeof target!=="string" || !target.length || target.length>32768 || target.includes("\0"))return refused;
  if (b.tool!=="shell" && ((b.tool!=="read_workspace" && b.tool!=="write_result") ||
      !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/.test(target)))return refused;
  yield* rows("UPDATE sobol_control_authority SET policy=policy WHERE singleton=1");
  const [job]=yield* rows(`SELECT j.*,a.branch,a.org,a.generation+1 AS generation FROM sobol_control_native_grants n
    JOIN sobol_control_native_orders j ON j.thread=n.thread AND j.attempt=n.turn_attempt
    JOIN sobol_control_activations a ON a.id=j.activation WHERE n.bearer_sha=? AND n.turn_attempt=?
    AND j.native_session=? AND j.model=?`,sha(bearer),b.turnAttempt,b.rootSession,b.model);
  if (!job || !(yield* managedPlanInput(job))) return refused;
  yield* managedProducer(job);
  const thread=String(job.thread),workOrderId=String(job.order_id);
  const [post]=yield* rows(`SELECT 1 FROM sobol_control_native_plan_posts p
    JOIN sobol_control_plan_snapshots s ON s.thread=p.thread AND s.context=p.context
    JOIN sobol_control_plan_versions v ON v.thread=p.thread AND v.revision=s.revision AND v.digest=s.digest
    WHERE p.thread=? AND p.context=? LIMIT 1`,thread,b.context);
  if (!post) return refused;
  const [grant]=yield* rows(`SELECT g.actions,p.classes AS profile,d.classes AS classes
    FROM sobol_control_delegate_bounds d JOIN sobol_control_delegation_profiles p ON p.parent=d.parent
    JOIN sobol_delegation_grants g ON g.work_order=d.work AND g.parent_order=d.parent AND g.state='active'
    WHERE d.work=?`,workOrderId);
  if (!grant) return refused;
  const actionDigest=sha(JSON.stringify([b.tool,target]));
  const profile=JSON.parse(String(grant.profile)) as Record<string,string[]>;
  const allowed = (JSON.parse(String(grant.actions)) as string[]).includes(actionDigest) &&
    (JSON.parse(String(grant.classes)) as string[]).some(c=>(b.tool==="shell" ? c==="produce" || c==="read" : c===(b.tool==="read_workspace"?"read":"produce")) && profile[c]?.includes(actionDigest));
  const eventId="managed-tool."+sha(JSON.stringify([thread,b.turnAttempt,b.invocation]));
  const [prior]=yield* rows("SELECT payload_json FROM orchestration_events WHERE event_id=?",eventId);
  const receipt={thread,workOrderId,generation:Number(job.generation),turnAttempt:b.turnAttempt,sessionID:b.rootSession,
    context:b.context,invocation:b.invocation,actionDigest,allowed};
  if (prior) {
    if (!allowed && prior.payload_json===JSON.stringify(receipt)) return {...receipt,error:"tool_forbidden" as const,eventId};
    return refused; // Never issue another positive execution receipt, including after a lost acknowledgement.
  }
  if (allowed && b.kind==="office.tool.check") return {...receipt,phase:"checked" as const};
  yield* rows(`INSERT INTO orchestration_events
    (event_id,aggregate_kind,stream_id,stream_version,event_type,occurred_at,command_id,correlation_id,actor_kind,payload_json,metadata_json,application_event_version)
    SELECT ?,'sobol-managed-tool',?,COALESCE(MAX(stream_version),0)+1,'sobol.tool.admission',?,?,?,'server',?,?,2
    FROM orchestration_events WHERE aggregate_kind='sobol-managed-tool' AND stream_id=?`,eventId,thread,
    new Date().toISOString(),eventId,workOrderId,JSON.stringify(receipt),JSON.stringify({origin:"live",...(isHermesInstance(job.instance)?{}:{openCodeProductTree})}),thread);
  return allowed ? {...receipt,phase:"reserved" as const,eventId} : {...receipt,error:"tool_forbidden" as const,eventId};
}

export const admitManagedTool=(sql:SqlClient.SqlClient,auth:string,b:Record<string,unknown>)=>
  sql.withTransaction(execute(sql,nativeToolAdmission(auth.slice(7),b))).pipe(Effect.catchCause(()=>Effect.succeed(refused)));
