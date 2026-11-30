import {parseSobolStreamMessage,type SobolOutput,type StreamMessage} from "@t3tools/contracts/sobol-office";
import {identify,OfficeFault,rows,type OfficeCaller,type Program,type Scope} from "./officeAuthority.ts";
import {officeProgram} from "./officeProgram.ts";
import {officeServerEpoch,resumeCursor,streamCursor} from "./officeRead.ts";
import {registerOfficeListener} from "./officeSignal.ts";

export type OfficeObserveInput={scope:Scope;afterCommitSeq:number;cursor?:string;serverEpoch?:string;grantEpoch?:number;bindingEpoch?:number};
type Page=Exclude<SobolOutput<"events.read">,{error:unknown}>;
type Reason=Extract<StreamMessage,{kind:"resnapshot_required"}>["reason"];

export function* readOfficeFrame(caller:OfficeCaller,input:OfficeObserveInput,rangeStart:number,
  pageCursor:string|undefined):Program<{page:Page;policy:number;generation:number;cursor:string;reason:Reason|null}>{
  const query=(after:number,cursor?:string)=>officeProgram(caller,"events.read",{scope:input.scope,readPoint:{mode:"live"},
    args:{afterCommitSeq:after},page:{limit:100,...(cursor?{cursor}:{})}});
  let page=yield* query(rangeStart,pageCursor) as Program<SobolOutput<"events.read">>;
  let reason:Reason|null=null;
  if("error" in page){
    const code=page.error.code;
    if(code==="CURSOR_EXPIRED")reason="expired";
    else if(code==="RESNAPSHOT_REQUIRED"||code==="PAYLOAD_TOO_LARGE")reason="oversize_transaction";
    else if(code==="READ_POINT_MISMATCH"||code==="HISTORY_UNAVAILABLE")reason="gap";
    else throw new OfficeFault(code,page.error.detail);
    // A terminal frame still requires current authorization. Derive coverage
    // and head on the same SQLite transaction without loading any old events.
    const [head]=yield* rows("SELECT COALESCE(MAX(seq),0) AS seq FROM sobol_control_commits");
    page=yield* query(Number(head!.seq)) as Program<SobolOutput<"events.read">>;
    if("error" in page)throw new OfficeFault(page.error.code,page.error.detail);
  }
  const actor=yield* identify(caller);
  const [row]=yield* rows("SELECT policy FROM sobol_control_authority");
  const policy=Number(row!.policy);
  if(input.serverEpoch!==undefined&&input.serverEpoch!==officeServerEpoch)reason="epoch_changed";
  else if(input.grantEpoch!==undefined&&input.grantEpoch!==policy)reason="policy_changed";
  else if(input.bindingEpoch!==undefined&&input.bindingEpoch!==actor.epoch)reason="epoch_changed";
  else if(input.cursor){
    try{if(resumeCursor(input.cursor,actor,input.scope,policy)!==input.afterCommitSeq)reason="expired";}
    catch(e){if(!(e instanceof OfficeFault&&e.code==="CURSOR_EXPIRED"))throw e;reason="expired";}
  }
  return {page,policy,generation:actor.epoch,reason,cursor:streamCursor(actor,input.scope,policy,page.data.deliveredThroughCommitSeq)};
}

type Reader=(input:OfficeObserveInput,start:number,cursor?:string)=>Promise<ReturnType<typeof readOfficeFrame> extends Program<infer R>?R:never>;
export async function* observeOfficeFrames(input:OfficeObserveInput,read:Reader):AsyncGenerator<StreamMessage>{
  let pending=false,wake:(()=>void)|undefined;
  const unregister=registerOfficeListener(()=>{pending=true;wake?.();});
  let after=input.afterCommitSeq,rangeStart=after,pageCursor:string|undefined,first=true,lastHeartbeat=0;
  let grantEpoch=input.grantEpoch,bindingEpoch=input.bindingEpoch;
  try{
    for(;;){
      const started = performance.now();
      pending=false;
      const state=await read(first?input:{scope:input.scope,afterCommitSeq:after,...(grantEpoch===undefined?{}:{grantEpoch}),...(bindingEpoch===undefined?{}:{bindingEpoch})},rangeStart,pageCursor);
      const {page}=state;
      const common={schemaVersion:"sobol.office-mcp.v1",serverEpoch:officeServerEpoch,coverage:page.coverage};
      if(state.reason){
        yield parseSobolStreamMessage({...common,kind:"resnapshot_required",reason:state.reason,headCommitSeq:page.data.headCommitSeq});
        return;
      }
      grantEpoch=state.policy;bindingEpoch=state.generation;
      const next=page.data.deliveredThroughCommitSeq;
      if(first||page.data.events.length||next>after){
        yield parseSobolStreamMessage({...common,kind:"events",bindingEpoch,grantEpoch,scope:input.scope,readPoint:page.readPoint,
          events:page.data.events,deliveredThroughCommitSeq:next,cursor:state.cursor});
        lastHeartbeat=Date.now();
      }else if(Date.now()-lastHeartbeat>=15000){
        lastHeartbeat=Date.now();
        yield parseSobolStreamMessage({...common,kind:"heartbeat",bindingEpoch,grantEpoch,headCommitSeq:page.data.headCommitSeq});
      }
      first=false;after=next;pageCursor=page.page.nextCursor??undefined;
      if(pageCursor)continue;
      rangeStart=after;
      if(!pending)await new Promise<void>(resolve=>{
        const timer=setTimeout(signal,250);
        function signal(){clearTimeout(timer);wake=undefined;resolve();}
        wake=signal;if(pending)signal();
      });
      // Combine a fast sequence of commits into the existing authorized cursor
      // read. An initial frame, an idle wake and outstanding pages stay immediate.
      const remaining = 100 - (performance.now() - started);
      if (pending && remaining > 0) await new Promise<void>(resolve => setTimeout(resolve, remaining));
    }
  }finally{unregister();wake?.();}
}
