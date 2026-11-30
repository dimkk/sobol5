import type * as SqlClient from "effect/sql/SqlClient";
import * as Effect from "effect/Effect";
import * as Stream from "effect/Stream";
import {execute} from "./orgRuntime.ts";
import {officeProgram} from "./officeProgram.ts";
import {identify,rows,type OfficeCaller,type Scope,type Program} from "./officeAuthority.ts";
import {officeServerEpoch,resumeCursor,streamCursor} from "./officeRead.ts";
import {registerOfficeListener} from "./officeSignal.ts";
import type {SobolOutput} from "@t3tools/contracts/sobol-office";

export type OfficeObserveInput={scope:Scope;afterCommitSeq:number;cursor?:string;serverEpoch?:string;grantEpoch?:number;bindingEpoch?:number};
type Page=Exclude<SobolOutput<"events.read">,{error:unknown}>;

function* readPage(caller:OfficeCaller,input:OfficeObserveInput,after:number,pageCursor:string|undefined):Program<{
  page:Page;policy:number;generation:number;cursor:string;resume:number|null}>{
  const raw=yield* officeProgram(caller,"events.read",{scope:input.scope,readPoint:{mode:"live"},args:{afterCommitSeq:after},
    page:{limit:100,...(pageCursor?{cursor:pageCursor}:{})}});
  const page=raw as SobolOutput<"events.read">;
  if("error" in page)throw new Error(page.error.code);
  const actor=yield* identify(caller);
  const [row]=yield* rows("SELECT policy FROM sobol_control_authority");
  const policy=Number(row!.policy);
  const resume=input.cursor?resumeCursor(input.cursor,actor,input.scope,policy):null;
  return {page,policy,generation:actor.epoch,resume,cursor:streamCursor(actor,input.scope,policy,page.data.deliveredThroughCommitSeq)};
}

export function officeObserve(sql:SqlClient.SqlClient,caller:OfficeCaller,input:OfficeObserveInput){
  async function* frames(){
    // Register before any high-water read. Publication during catch-up sets
    // this latch; the next durable read starts after the last applied group.
    let pending=0,signal:(()=>void)|undefined,active=true;
    const unregister=registerOfficeListener(()=>{if(active){pending++;signal?.();}});
    let after=input.afterCommitSeq,pageCursor:string|undefined,rangeStart=after;
    let policy=input.grantEpoch,generation=input.bindingEpoch,lastHeartbeat=0,first=true;
    try{
      while(active){
        const buffered=pending; pending=0;
        const state=await Effect.runPromise(sql.withTransaction(execute(sql,readPage(caller,
          first?input:{scope:input.scope,afterCommitSeq:after},rangeStart,pageCursor))));
        const {page}=state;
        const common={schemaVersion:"sobol.office-mcp.v1",serverEpoch:officeServerEpoch,coverage:page.coverage};
        const reason=input.serverEpoch&&input.serverEpoch!==officeServerEpoch?"epoch_changed":
          policy!==undefined&&policy!==state.policy?"policy_changed":
          generation!==undefined&&generation!==state.generation?"epoch_changed":
          first&&input.cursor&&state.resume!==after?"expired":buffered>2048?"gap":null;
        if(reason){yield {...common,kind:"resnapshot_required",reason,headCommitSeq:page.data.headCommitSeq};return;}
        policy=state.policy;generation=state.generation;
        const next=page.data.deliveredThroughCommitSeq;
        if(first||page.data.events.length||next>after){
          yield {...common,kind:"events",bindingEpoch:generation,grantEpoch:policy,scope:input.scope,readPoint:page.readPoint,
            events:page.data.events,deliveredThroughCommitSeq:next,cursor:state.cursor};
        }else if(Date.now()-lastHeartbeat>=15000){
          lastHeartbeat=Date.now();
          yield {...common,kind:"heartbeat",bindingEpoch:generation,grantEpoch:policy,headCommitSeq:page.data.headCommitSeq};
        }
        first=false;after=next;pageCursor=page.page.nextCursor??undefined;
        if(pageCursor)continue;
        rangeStart=after;
        // Coalesced wakeups are sufficient. Periodic observation picks up
        // independent CLI writers which have no in-process notifier.
        if(!pending)await new Promise<void>(resolve=>{
          const timer=setTimeout(wake,250);
          function wake(){clearTimeout(timer);signal=undefined;resolve();}
          signal=wake;if(pending)wake();
        });
      }
    }finally{active=false;unregister();signal?.();}
  }
  return Stream.fromAsyncIterable(frames(),e=>e instanceof Error?e:new Error("Office stream unavailable"));
}
