import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import {McpProtocol} from "effect/ai";
import type {ResourceDescriptor} from "@t3tools/contracts/sobol-office";
import {decodeSobolResource,parseSobolWire} from "@t3tools/contracts/sobol-office";
import {registerOfficeListener} from "./officeSignal.ts";

import type {ResourceVersion} from "./officeResource.ts";
type Access={key:string;read:(descriptor:ResourceDescriptor,prior?:ResourceVersion)=>Effect.Effect<ResourceVersion,string>};
export class OfficeSubscriptionAccess extends Context.Service<OfficeSubscriptionAccess,Access>()("t3/sobol/officeSubscription/OfficeSubscriptionAccess") {}
type Invocation={client:{id:number};requestId:string|number};
type NativeSend=(version:string,client:number,packet:{tag:string;payload:unknown})=>Effect.Effect<void>;
type NativeListen<A,E,R>=(input:unknown,invocation:Invocation)=>Effect.Effect<A,E,R>;
type NativeContext={sendNotification?:NativeSend;serverInfo:{name:string;version:string}};
const version="2026-07-28";
const used=new Map<string,number>();

function makeWake(){
  let wake:(()=>void)|undefined,pending=false;
  const off=registerOfficeListener(()=>{pending=true;wake?.();});
  const wait=()=>Effect.callback<void>(resume=>{
    if(pending){pending=false;resume(Effect.void);return;}
    wake=()=>{pending=false;wake=undefined;resume(Effect.void);};
    return Effect.sync(()=>{wake=undefined;});
  }).pipe(Effect.timeoutOption("500 millis"),Effect.asVoid);
  return {wait,close:()=>{off();wake?.();}};
}

// T3 still negotiates, decodes, frames, cancels and finishes the native POST
// SSE. This adapter directs domain notifications to this request's client ID.
function listen<A,E,R>(context:NativeContext,original:NativeListen<A,E,R>,input:unknown,invocation:Invocation) {
  const notifications=(input as {notifications?:{resourceSubscriptions?:string[]}})?.notifications;
  const uris=notifications?.resourceSubscriptions;
  if (!Array.isArray(uris) || !uris.some(uri=>uri.startsWith("sobol://"))) return original(input,invocation);
  return Effect.gen(function*(){
    const access=yield* Effect.withFiber(f=>Effect.succeed(Context.getOrUndefined(f.context,OfficeSubscriptionAccess)));
    const send=context.sendNotification;
    if(!send)return yield* original(input,invocation);
    const meta={"io.modelcontextprotocol/subscriptionId":invocation.requestId};
    const complete={_meta:{...meta,"io.modelcontextprotocol/serverInfo":{name:context.serverInfo.name,version:context.serverInfo.version}},resultType:"complete"};
    const ack=(honored:readonly string[])=>send(version,invocation.client.id,{tag:"notifications/subscriptions/acknowledged",
      payload:{_meta:meta,notifications:{resourceSubscriptions:honored}}});
    const accepted=yield* Effect.try({try:()=>{
      parseSobolWire("ModernSubscriptionsListenInput",input);
      return uris.map(uri=>({uri,descriptor:decodeSobolResource(uri)}));
    },catch:()=>"INVALID_ARGUMENT"}).pipe(Effect.orElseSucceed(()=>[]));
    if(!access || !accepted.length || accepted.length>16 || new Set(uris).size!==uris.length ||
       (used.get(access.key)??0)+accepted.length>16) {
      yield* ack([]);return complete;
    }
    // Acquisition is synchronous and scoped; concurrent listeners cannot
    // split one identity's sixteen slots or leak them on client cancellation.
    const lease=yield* Effect.acquireRelease(Effect.sync(()=>{
      const n=used.get(access.key)??0;
      if(n+accepted.length>16)return null;
      used.set(access.key,n+accepted.length);
      return makeWake();
    }),latch=>Effect.sync(()=>{
      if(!latch)return;
      latch.close();
      const next=(used.get(access.key)??0)-accepted.length;
      if(next>0)used.set(access.key,next);else used.delete(access.key);
    }));
    if(!lease){yield* ack([]);return complete;}
    const observed=yield* Effect.forEach(accepted,entry=>access.read(entry.descriptor)).pipe(Effect.orElseSucceed(()=>[]));
    if(observed.length!==accepted.length){yield* ack([]);return complete;}
    yield* ack(uris);
    while(true){
      yield* lease.wait();
      for(let i=0;i<accepted.length;i++){
        const entry=accepted[i]!,old=observed[i]!;
        const next=yield* access.read(entry.descriptor,old).pipe(Effect.orElseSucceed(()=>null));
        if(!next || next.stamp!==old.stamp)return complete;
        observed[i]=next;
        if(next.version===old.version)continue;
        yield* send(version,invocation.client.id,{tag:"notifications/resources/updated",payload:{uri:entry.uri,_meta:meta}});
      }
    }
  }).pipe(Effect.scoped);
}

type InstallationTarget = {
  context: NativeContext;
  install: <A,E,R>(protocol:unknown, rpcs:unknown, handlers:Record<string,NativeListen<A,E,R>>) => unknown;
};

// The SDK erases the installer's requirements at its public protocol boundary.
// Preserve its complete result type; only the registration target is decorated.
function directNotifications<Core,Lifecycle,Result>(
  install:(core:Core,lifecycle:Lifecycle,target:InstallationTarget)=>Result,
): typeof install {
  return (core,lifecycle,target)=>install(core,lifecycle,{
    ...target,
    install:<A,E,R>(protocol:unknown,rpcs:unknown,handlers:Record<string,NativeListen<A,E,R>>)=>{
      const native=handlers["subscriptions/listen"];
      if(!native)return target.install(protocol,rpcs,handlers);
      return target.install(protocol,rpcs,{...handlers,
        "subscriptions/listen":(input:unknown,invocation:Invocation)=>listen(target.context,native,input,invocation)});
    },
  });
}

const stock=McpProtocol.v2026_07_28;
export const officeProtocol:typeof stock={...stock,installHandlers:directNotifications(stock.installHandlers)};
