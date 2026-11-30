import { officeHostIO } from "./officeHostIO.ts";
import { officeReviewerContext } from "./officeManagedReview.ts";
import { CommandId, MessageId, ProjectId, ProviderInstanceId, RunId, ThreadId } from "@t3tools/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Schema from "effect/Schema";
import * as SqlClient from "effect/sql/SqlClient";
import { officeRepairEvidence } from "./officeRepairEvidence.ts";
import { prepareRepairAttachments } from "./officeRepairAttachments.ts";
import { ServerConfig } from "../config.ts";
import { attachNativeWorkspace, terminalWorkspace } from "./officeNativeAdmission.ts";
import { prepareOfficeWorktree, sealOfficeWorktree, prepareReviewerTree } from "./officeWorktree.ts";
import { ThreadLaunchService } from "../orchestration-v2/ThreadLaunchService.ts";
import { OrchestratorV2 } from "../orchestration-v2/Orchestrator.ts";
import { ProviderRegistry } from "../provider/ProviderRegistry.ts";
import { execute } from "./orgRuntime.ts";
import { OfficeFault, rows, type Program } from "./officeAuthority.ts";
import { readActivation, releasePreparedActivation, failPendingActivation } from "./officeActivation.ts";
import { nativeSelectionCatalog } from "./nativeModelSelection.ts";
import { notifyOfficeCommit } from "./officeSignal.ts";

const storedReview=Schema.fromJsonString(Schema.Struct({
  producerWorkOrderId:Schema.String,
  artifact:Schema.Struct({id:Schema.String,digest:Schema.String,oid:Schema.String,name:Schema.String}),
  criteria:Schema.Struct({id:Schema.String,revision:Schema.Int,digest:Schema.String,body:Schema.String}),
  input:Schema.Struct({path:Schema.String,oid:Schema.String,digest:Schema.String}),
  plan:Schema.Struct({revision:Schema.Int,steps:Schema.Array(Schema.Unknown),digest:Schema.String}),
}));
const storedPrompt=Schema.fromJsonString(Schema.Struct({reviewBaseTree:Schema.optional(Schema.NullOr(Schema.String))}));
const storedRepair=Schema.fromJsonString(Schema.Struct({
  assets:Schema.Array(Schema.Struct({name:Schema.String,oid:Schema.String,mediaType:Schema.String})),
}));
const invalidEvidence=()=>new OfficeFault("EVIDENCE_INVALID","The native work-order evidence failed its persisted schema.");

export class OfficeActivationWorker extends Context.Service<OfficeActivationWorker,{
  seal:(thread:string)=>Effect.Effect<void,unknown>;
  stop:(thread:string,run:string,command:string)=>Effect.Effect<void,unknown>;
  run:(operation:string,willRetry:boolean)=>Effect.Effect<void,unknown>
}>()("t3/sobol/officeActivationWorker") {}
export const activationWorkerLayer=Layer.effect(OfficeActivationWorker,Effect.gen(function*(){
  const config=yield* ServerConfig;
  const sql=yield* SqlClient.SqlClient, launch=yield* ThreadLaunchService, orchestrator=yield* OrchestratorV2, registry=yield* ProviderRegistry;
  const tx=<T>(g:Program<T>)=>sql.withTransaction(execute(sql,g));
  const lookup=(id:string)=>Effect.flatMap(registry.getProviders,providers=>tx(readActivation(id,nativeSelectionCatalog(providers),officeRepairEvidence,officeReviewerContext)));
  const process=Effect.fn("sobol.activateNativeOrders")(function*(id:string) {
    const current=yield* lookup(id);
    if(!current)return;
    if(current.a.status==="preparing"){
      for (const j of current.jobs) {
        if(j.prepared)continue;
        if(!(yield* lookup(id)))return;
        let tree=j.tree_oid===null?null:String(j.tree_oid);
        if(j.review_context){
          const review=yield* Schema.decodeUnknownEffect(storedReview)(String(j.review_context)).pipe(Effect.mapError(invalidEvidence));
          const prompt=yield* Schema.decodeUnknownEffect(storedPrompt)(String(j.prompt)).pipe(Effect.mapError(invalidEvidence));
          // The original workspace and reviewed leaf bytes were selected by the
          // Office transaction. Local copies are created only from those Git OIDs.
          tree=yield* officeHostIO("prepare reviewer workspace",()=>prepareReviewerTree(review,prompt.reviewBaseTree??null));
          yield* sql`UPDATE sobol_control_native_orders SET tree_oid=${tree},prompt=json_set(prompt,'$.workspaceTree',${tree})
            WHERE thread=${String(j.thread)} AND prepared=0`;
        }
        const worktreePath=yield* officeHostIO("prepare work-order workspace",()=>prepareOfficeWorktree(String(j.thread),tree));
        yield* launch.launch({commandId:CommandId.make(String(j.create_id)),threadId:ThreadId.make(String(j.thread)),
          projectId:ProjectId.make(String(j.project)),title:String(j.title),generateTitle:false,titleRenamed:true,
          workspaceStrategy:{type:"existing_worktree",worktreePath,branch:"main"},modelSelection:{instanceId:ProviderInstanceId.make(String(j.instance)),model:String(j.model)},
          runtimeMode:"approval-required",interactionMode:"default",createdBy:"user",creationSource:"server"});
        yield* sql`UPDATE sobol_control_native_orders SET prepared=1 WHERE thread=${String(j.thread)}`;
      }
      const catalog=nativeSelectionCatalog(yield* registry.getProviders);
      yield* tx(releasePreparedActivation(id,catalog,officeRepairEvidence,officeReviewerContext));
      yield* Effect.sync(notifyOfficeCommit);
    }
    // Preparation may have pinned the reviewer workspace and updated its
    // issued prompt. Reload the committed bytes before the native command.
    const ready=yield* lookup(id);
    if(!ready)return;
    for (const j of ready.jobs) {
      if(j.settled)continue;
      if(j.submitted || j.attempt)return;
      if(!(yield* lookup(id)))return;
      // Command and message IDs were committed with the authorized intent. T3
      // replays its existing receipt if the worker loses its acknowledgement.
      const repair=j.repair_evidence?yield* Schema.decodeUnknownEffect(storedRepair)(String(j.repair_evidence)).pipe(Effect.mapError(invalidEvidence)):null;
      const attachments=repair?yield* officeHostIO("prepare repair attachments",()=>prepareRepairAttachments(String(j.thread),String(j.message),
        repair.assets,config.attachmentsDir)):[];
      yield* orchestrator.dispatch({type:"message.dispatch",commandId:CommandId.make(String(j.dispatch_id)),
        threadId:ThreadId.make(String(j.thread)),messageId:MessageId.make(String(j.message)),text:String(j.prompt),
        attachments,dispatchMode:{type:"queue_after_active"},createdBy:"user",creationSource:"server"});
      yield* sql`UPDATE sobol_control_native_orders SET submitted=1 WHERE thread=${String(j.thread)}`;
      return;
    }
  });
  const stop = Effect.fn("sobol.interruptNativeOrder")(function*(thread:string,run:string,command:string){
    const [active]=yield* sql`SELECT 1 FROM orchestration_v2_projection_runs WHERE thread_id=${thread} AND run_id=${run}
      AND status IN ('preparing','queued','starting','waiting','running')`;
    if(active)yield* orchestrator.dispatch({type:"run.interrupt",commandId:CommandId.make(command),
      threadId:ThreadId.make(thread),runId:RunId.make(run),holdQueue:true,reason:"Sobol work-order scope was paused."});
  });
  const seal = Effect.fn("sobol.sealNativeOrder")(function*(thread:string){
    const current=yield* tx(terminalWorkspace(thread));
    if(!current)return;
    const snapshot=yield* officeHostIO("seal work-order workspace",()=>sealOfficeWorktree(thread,current.tree));
    yield* tx(attachNativeWorkspace(thread,snapshot));
    yield* Effect.sync(notifyOfficeCommit);
  });
  const domainFailure=(error:unknown):OfficeFault|undefined=>
    error instanceof OfficeFault?error:typeof error==="object" && error!==null && "cause" in error && error.cause instanceof OfficeFault?error.cause:undefined;
  const run=Effect.fn("OfficeActivationWorker.run")((id:string,willRetry:boolean)=>process(id).pipe(
    Effect.catchIf(error=>!willRetry || domainFailure(error)!==undefined,error=>tx((function*():Program<void>{
      const [a]=yield* rows("SELECT * FROM sobol_control_activations WHERE id=?",id);
      if(a)yield* failPendingActivation(a,domainFailure(error)?.code??"TEMPORARILY_UNAVAILABLE");
    })()).pipe(Effect.tap(()=>Effect.sync(notifyOfficeCommit)))),
  ));
  return OfficeActivationWorker.of({seal,stop,run});
}));
