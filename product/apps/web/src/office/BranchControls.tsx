import { useState } from "react";
import type { SobolOperation } from "@t3tools/contracts/sobol-office";
import { Action } from "./Action";
import { Funding } from "./Funding";
import type { Branch, Capabilities } from "./read";
import type { Call, Expected, Receipt, Scope } from "./model";

export function BranchControls({call,scope,branch,capabilities,expected,onReceipt}:{
  call:Call; scope:Scope; branch:Branch; capabilities:Capabilities; expected:Expected; onReceipt:(r:Receipt)=>void;
}){
  const operations=capabilities.availableOperations;
  const [action,choose]=useState<SobolOperation|null>(null);
  const [model,selectModel]=useState("");
  const allowedModel=capabilities.allowedModelIds.includes(model)?model:capabilities.allowedModelIds[0];
  const choices: [SobolOperation,string,boolean][]=[
    ["branch.configure","Изменить модель",branch.parentBranchId!==null && branch.activationGeneration===0 && branch.executionState==="paused" && scope.rootId===null && scope.extent==="subtree" && !!allowedModel],
    ["budget.allocate","Выделить бюджет",true],
    ["scope.resume","Возобновить исполнение",branch.executionState==="paused"],
    ["scope.pause","Приостановить исполнение",branch.executionState!=="paused"],
  ];
  return <section><h2>Исполнение ветви</h2><p>{branch.name} · {branch.executionState} · поколение {branch.activationGeneration}</p>
    <div className="so-toolbar">{choices.filter(([op])=>op==="budget.allocate"?branch.parentBranchId!==null:operations.includes(op)).map(([op,label,enabled])=><button key={op}
      disabled={!enabled} aria-pressed={op===action} onClick={()=>choose(op)}>{label}</button>)}</div>
    {action==="branch.configure"&&allowedModel&&<label>Разрешённая модель<select value={allowedModel} onChange={e=>selectModel(e.target.value)}>
      {capabilities.allowedModelIds.map(id=><option key={id}>{id}</option>)}</select></label>}
    {action==="budget.allocate"&&<Funding call={call} target={scope} targetExpected={expected} parentBranchId={branch.parentBranchId} onReceipt={onReceipt}/>}
    {action&&action!=="budget.allocate"&&choices.some(([op,,enabled])=>op===action&&enabled)&&operations.includes(action)&&
      <Action key={[scope.branchId,action,action==="branch.configure"?allowedModel:""].join("/")} op={action} call={call} scope={scope} expected={expected}
        locked={action==="branch.configure"&&allowedModel?{targetBranchId:scope.branchId,modelId:allowedModel}:undefined} onReceipt={onReceipt}/>}
  </section>;
}
