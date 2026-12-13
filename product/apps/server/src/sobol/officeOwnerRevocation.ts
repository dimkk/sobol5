import type { OwnerOverview } from "@t3tools/contracts/sobol-office";
import { delegationProgram } from "./delegation.ts";
import { isRecord } from "./intent.ts";
import { fail, hash, rows, type Program } from "./officeAuthority.ts";
import { ownerAllowanceTarget } from "./officeOwnerAllowance.ts";
import { publishNative } from "./officeNativeHistory.ts";
import { instanceId, type Graph } from "./orgTime.ts";

type Delegations = NonNullable<OwnerOverview["delegations"]>;

// Only the current branch's physical order IDs can be addressed. Imported
// history and copied obligations in a fork never acquire a local grant here.
export function* localDelegations(g:Graph):Program<Delegations> {
  if(!(yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_delegation_grants'")).length)return [];
  const orders=new Map([...g.nodes.values()].filter(e=>e.kind==="order").map(e=>[instanceId(g.namespace,e.key),e.key]));
  if(!orders.size)return [];
  const ids=JSON.stringify([...orders.keys()]);
  const grants=yield* rows(`SELECT d.work_order,d.parent_order,d.units,d.returned,
    CASE WHEN d.state='closed' THEN 'closed' WHEN d.expires_at<=unixepoch() THEN 'expired' ELSE 'active' END AS state
    FROM json_each(?) i JOIN sobol_delegation_grants d ON d.work_order=i.value ORDER BY d.work_order`,ids);
  if(!grants.length)return [];
  const items:Delegations=grants.map(row=>({
    workOrderId:String(row.work_order),parentOrderId:row.parent_order===null?null:String(row.parent_order),
    units:Number(row.units),returned:Number(row.returned),state:row.state==="active"?"active":row.state==="expired"?"expired":"closed",
    descendants:0,running:false,unsettled:false
  }));
  const byId=new Map(items.map(item=>[item.workOrderId,item]));
  const jobs=yield* rows(`SELECT j.order_id,j.usage_problem,a.status FROM sobol_control_native_orders j
    JOIN sobol_control_activations a ON a.id=j.activation
    WHERE a.branch=? AND j.settled=0`,g.branch);
  for(const job of jobs){
    const item=byId.get(String(job.order_id));
    if(item){
      item.running ||= ["preparing","ready","running"].includes(String(job.status));
      item.unsettled ||= job.usage_problem!==null;
    }
  }
  const holds=yield* rows(`SELECT e.work FROM sobol_control_charge_evidence e
    JOIN sobol_control_charges c ON c.attempt=e.attempt AND c.branch=e.branch
    WHERE e.branch=? AND e.action='reserve' AND c.settlement IS NULL`,g.branch);
  for(const hold of holds){
    const item=byId.get(instanceId(g.namespace,String(hold.work)));
    if(item)item.unsettled=true;
  }
  const legacy=yield* rows(`SELECT work_order_id FROM sobol_model_attempts
    WHERE state<>'settled' AND work_order_id IN (SELECT value FROM json_each(?))`,ids);
  for(const row of legacy){
    const item=byId.get(String(row.work_order_id));
    if(item)item.unsettled=true;
  }
  const tools=yield* rows(`SELECT work_order_id,invocation_id,generation FROM sobol_tool_reservations
    WHERE work_order_id IN (SELECT value FROM json_each(?))`,ids);
  for(const row of tools){
    const id=String(row.work_order_id),item=byId.get(id);
    if(!item)continue;
    const key="n."+hash([g.namespace,orders.get(id),"tool",[row.invocation_id,row.generation]]).slice(0,38);
    if(!["settled","cancelled","historical"].includes(g.nodes.get(key)?.state??""))item.unsettled=true;
  }
  for(const e of g.nodes.values()){
    if(e.kind!=="effect"||!e.parent||!["unknown","reconcile"].includes(e.state??""))continue;
    const item=byId.get(instanceId(g.namespace,e.parent));
    if(item)item.unsettled=true;
  }
  // Descendants follow D1 funding links, not the visual reporting tree.
  // Even a closed child's outstanding physical liability remains visible.
  for(const item of items){
    let parent=item.parentOrderId,depth=0;
    while(parent!==null){
      const ancestor=byId.get(parent);
      if(!ancestor||++depth>=items.length)fail("BINDING_STALE","Delegation lineage is unavailable.");
      if(item.state!=="closed")ancestor.descendants++;
      ancestor.running ||= item.running;
      ancestor.unsettled ||= item.unsettled;
      parent=ancestor.parentOrderId;
    }
  }
  return items;
}

// Revocation closes authority in one writer transaction. It neither cancels
// a provider call already sent nor releases the wallet's outstanding holds.
export function* revokeDelegation(sessionId:string,raw:unknown){
  if(!isRecord(raw)||Object.keys(raw).sort().join()!=="expected,requestId,scope,workOrderId"||
     typeof raw.workOrderId!=="string")fail("INVALID_ARGUMENT","Choose a funded work order.");
  const {g,key,prior,signature,requestId,expected}=yield* ownerAllowanceTarget(sessionId,raw,"owner.revoke");
  if(g.nodes.get(key)?.kind!=="order")fail("INVALID_ARGUMENT","Choose a funded work order.");
  const [grant]=yield* rows("SELECT state FROM sobol_delegation_grants WHERE work_order=?",raw.workOrderId);
  if(!grant||grant.state!==(prior?"closed":"active"))fail("BINDING_STALE","The selected delegation is unavailable.");
  const receipt=yield* delegationProgram({op:"delegation.cancel",branch:g.branch,request:"revoke."+requestId,
    expected,order:key});
  if(!Array.isArray(receipt.events)||!receipt.events.length||receipt.orderId!==raw.workOrderId||receipt.branch!==g.branch)
    fail("BINDING_STALE","The cancellation receipt does not match the order.");
  if(!prior)yield* publishNative(g.branch,{request:requestId,digest:signature});
  const [commit]=yield* rows("SELECT seq FROM sobol_control_commits WHERE branch=? AND request=? AND digest=?",g.branch,requestId,signature);
  if(!commit)fail("BINDING_STALE","Missing cancellation publication.");
  return {requestId,commitSeq:Number(commit.seq),workOrderId:raw.workOrderId,state:"closed" as const,closedCount:receipt.events.length};
}
