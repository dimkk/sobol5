import { CommandId, MessageId, ProjectId, ProviderInstanceId, ThreadId } from "@t3tools/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as SqlClient from "effect/sql/SqlClient";
import { ThreadLaunchService } from "../orchestration-v2/ThreadLaunchService.ts";
import { OrchestratorV2 } from "../orchestration-v2/Orchestrator.ts";
import { ProviderRegistry } from "../provider/ProviderRegistry.ts";
import { execute } from "./orgRuntime.ts";
import { historicalOrgGraph, orgAdmissionProgram, orgProgram, type OrgRow } from "./orgTime.ts";
import { fail, OfficeFault, rows, type Program } from "./officeAuthority.ts";
import { assertActivationAuthority, recordActivation } from "./officeActivation.ts";
import { nativeSelectionCatalog } from "./nativeModelSelection.ts";
import { permittedModelIds, type ModelCatalog } from "./officeModels.ts";
import { notifyOfficeCommit } from "./officeSignal.ts";

function* readActivation(id:string, catalog:ModelCatalog):Program<{a:OrgRow;jobs:OrgRow[]}|null> {
  const [a]=yield* rows("SELECT * FROM sobol_control_activations WHERE id=?",id);
  if (!a || !["preparing","ready"].includes(String(a.status))) return null;
  const g=yield* historicalOrgGraph(String(a.branch));
  const {actor,branch,scope}=yield* assertActivationAuthority(a,g);
  if(a.status==="preparing" && (a.generation!==branch.generation || a.revision!==g.at)) fail("GENERATION_CHANGED","Preparation was superseded.");
  const allowed=yield* permittedModelIds(actor,branch,scope,g,catalog);
  const jobs=yield* rows("SELECT * FROM sobol_control_native_orders WHERE activation=? ORDER BY thread",id);
  for (const j of jobs) {
    const model=catalog.get(String(j.model_id));
    if (!allowed.includes(String(j.model_id)) || model?.instanceId!==j.instance || model.model!==j.model)
      fail("MODEL_NOT_ALLOWED","The native instance or selected model is unavailable.");
  }
  return {a,jobs};
}
export class OfficeActivationWorker extends Context.Service<OfficeActivationWorker,{
  run:(operation:string,willRetry:boolean)=>Effect.Effect<void,unknown>
}>()("sobol/OfficeActivationWorker") {}
export const activationWorkerLayer=Layer.effect(OfficeActivationWorker,Effect.gen(function*(){
  const sql=yield* SqlClient.SqlClient, launch=yield* ThreadLaunchService, orchestrator=yield* OrchestratorV2, registry=yield* ProviderRegistry;
  const tx=<T>(g:Program<T>)=>sql.withTransaction(execute(sql,g));
  const lookup=(id:string)=>Effect.flatMap(registry.getProviders,providers=>tx(readActivation(id,nativeSelectionCatalog(providers))));
  const process=Effect.fn("sobol.activateNativeOrders")(function*(id:string) {
    const current=yield* lookup(id);
    if(!current)return;
    if(current.a.status==="preparing"){
      for (const j of current.jobs) {
        if(j.prepared)continue;
        if(!(yield* lookup(id)))return;
        yield* launch.launch({commandId:CommandId.make(String(j.create_id)),threadId:ThreadId.make(String(j.thread)),
          projectId:ProjectId.make(String(j.project)),title:String(j.title),generateTitle:false,titleRenamed:true,
          workspaceStrategy:{type:"root"},modelSelection:{instanceId:ProviderInstanceId.make(String(j.instance)),model:String(j.model)},
          runtimeMode:"approval-required",interactionMode:"default",createdBy:"user",creationSource:"server"});
        yield* sql`UPDATE sobol_control_native_orders SET prepared=1 WHERE thread=${String(j.thread)}`;
      }
      const catalog=nativeSelectionCatalog(yield* registry.getProviders);
      yield* tx((function*():Program<void>{
        const batch=yield* readActivation(id,catalog);
        if(!batch || batch.a.status!=="preparing")return;
        if(batch.jobs.some(j=>!j.prepared))fail("TEMPORARILY_UNAVAILABLE","Native threads are still being prepared.");
        const a=batch.a,branch=String(a.branch);
        yield* orgProgram({op:"resume",branch,root:a.root,scope:a.extent,request:"h2."+id,expected:a.revision,fenceAt:a.revision});
        for(const j of batch.jobs)if(!(yield* orgAdmissionProgram(String(j.order_id))).allowed)
          fail("PAUSED","A native order remains fenced.");
        yield* rows("UPDATE sobol_control_branches SET generation=generation+1 WHERE branch=?",branch);
        yield* rows("DELETE FROM sobol_control_pending WHERE branch=?",branch);
        yield* recordActivation(a,"ready");
      })());
      yield* Effect.sync(notifyOfficeCommit);
    }
    for (const j of current.jobs) {
      if(j.submitted)continue;
      if(!(yield* lookup(id)))return;
      // Command and message IDs were committed with the authorized intent. T3
      // replays its existing receipt if the worker loses its acknowledgement.
      yield* orchestrator.dispatch({type:"message.dispatch",commandId:CommandId.make(String(j.dispatch_id)),
        threadId:ThreadId.make(String(j.thread)),messageId:MessageId.make(String(j.message)),text:String(j.prompt),
        attachments:[],dispatchMode:{type:"queue_after_active"},createdBy:"user",creationSource:"server"});
      yield* sql`UPDATE sobol_control_native_orders SET submitted=1 WHERE thread=${String(j.thread)}`;
    }
  });
  return OfficeActivationWorker.of({run:(id,willRetry)=>process(id).pipe(Effect.catch(error=>{
    if(willRetry && !(error instanceof OfficeFault))return Effect.fail(error);
    return tx((function*():Program<void>{
      const [a]=yield* rows("SELECT * FROM sobol_control_activations WHERE id=?",id);
      if(!a || a.status==="cancelled" || a.status==="running")return;
      if(a.status==="ready"){
        const g=yield* historicalOrgGraph(String(a.branch));
        yield* orgProgram({op:"pause",branch:g.branch,root:a.root,scope:a.extent,request:"stop."+id,expected:g.at});
        yield* rows("UPDATE sobol_control_branches SET generation=generation+1 WHERE branch=?",g.branch);
        yield* rows("DELETE FROM sobol_control_pending WHERE branch=?",g.branch);
      }
      yield* recordActivation(a,"failed",error instanceof OfficeFault?error.code:"TEMPORARILY_UNAVAILABLE");
    })()).pipe(Effect.tap(()=>Effect.sync(notifyOfficeCommit)));
  }))});
}));
