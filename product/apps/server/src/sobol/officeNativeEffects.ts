import type { OrchestrationV2TurnItem } from "@t3tools/contracts";
import { historicalOrgGraph, recordNativeExternalEffect } from "./orgTime.ts";
import { hash, rows, type Program } from "./officeAuthority.ts";
import { hostFenceReason } from "./officeHostGuard.ts";

type ToolItem = Pick<OrchestrationV2TurnItem, "type"|"status"> & {
  id:string;threadId:string;runId:string|null;providerThreadId?:string|null|undefined;nativeItemRef?:{nativeId:string|null}|null|undefined;
  input?:unknown;toolName?:string|null;toolNonExecutionKind?:string|undefined;
};
const issued = new Set(["running","completed","failed","interrupted"]);

export function* observeOfficeNativeTool(thread:string,item:ToolItem):Program<void>{
  if ((item.type!=="command_execution" && item.type!=="dynamic_tool") || !issued.has(item.status) ||
      item.toolNonExecutionKind || item.threadId!==thread || !item.runId || !item.providerThreadId) return;
  if (!(yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_declared_effects' AND type='table'")).length) return;
  const jobs=yield* rows(`SELECT n.order_id,n.order_key,n.attempt,a.branch,a.generation,e.token,e.action_digest
    FROM sobol_control_native_orders n JOIN sobol_control_activations a ON a.id=n.activation
    JOIN sobol_control_declared_effects e ON e.order_id=n.order_id
    WHERE n.thread=? AND n.run=? AND n.provider_thread=? AND n.attempt IS NOT NULL`,thread,item.runId,item.providerThreadId);
  if (!jobs.length) return;
  let actionDigest:string;
  if (item.type==="command_execution"){
    if (typeof item.input!=="string") return;
    actionDigest="sha256:"+hash(["command_execution",item.input]);
  } else {
    if (!item.toolName || item.input===undefined) return;
    // Unrepresentable inputs cannot match a declared canonical action. Ordinary
    // unrelated provider tools must keep their native event handling.
    try {actionDigest="sha256:"+hash(["dynamic_tool",item.toolName,item.input]);} catch {return;}
  }
  const matches=jobs.filter(job=>job.action_digest===actionDigest);
  if (!matches.length) return;
  if (matches.length!==1) throw new Error("ambiguous declared external action for this work order");
  const job=matches[0]!;
  const branch=String(job.branch);
  if (yield* hostFenceReason(branch)) return;
  const graph=yield* historicalOrgGraph(branch);
  yield* recordNativeExternalEffect(graph,String(job.order_key),{
    format:"sobol.native-tool-effect.v1",operationId:String(job.token),actionDigest,workOrderId:String(job.order_id),
    threadId:thread,runId:item.runId,attemptId:String(job.attempt),generation:Number(job.generation)+1,
    providerThreadId:item.providerThreadId,turnItemId:item.id,
    nativeItemId:item.nativeItemRef?.nativeId??null,
  });
}
