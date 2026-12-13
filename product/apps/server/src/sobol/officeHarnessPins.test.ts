import assert from "node:assert/strict";
import { it } from "node:test";
import { createHash } from "node:crypto";
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { ServerProvider } from "@t3tools/contracts";
import { ownerProfiles } from "./officeOwnerView.ts";
import { installedHermesProfiles, hermesSelectionOptions } from "@t3tools/provider-acp-registry/server";
import { hash } from "./officeAuthority.ts";
import { measuredEffort, measuredHermesContext } from "./officePacerUsage.ts";
import { nativeSelectionId } from "./nativeModelSelection.ts";

it("keeps installed effort and source pinned at dispatch, including a deliberate no-reasoning profile",()=>{
  const base={instanceId:"sobol-hermes",model:"local-inert"};
  const modelId=nativeSelectionId(base);
  assert.equal(measuredEffort(base),null);
  assert.equal(measuredEffort({...base,instanceId:"local-oc"}),"default");
  assert.equal(measuredHermesContext(base,modelId),null);
  for(const effort of ["none","low","medium","high"]){
    const source=hash({effort,binary:"first"}),shim=hash("shim-v2");
    const options=hermesSelectionOptions({model:base.model,profileDigest:source,shimDigest:shim,effort});
    const selection={...base,options};
    const context=hash({harness:"hermes",modelId,effort,version:2,source,shim});
    const old=measuredHermesContext({...base,options:options.slice(0,2)},modelId);
    assert.equal(old,hash({harness:"hermes",modelId,effort,version:1,source}));
    assert.notEqual(old,context);
    const changedShim=hermesSelectionOptions({model:base.model,profileDigest:source,shimDigest:hash("next"),effort});
    assert.notEqual(measuredHermesContext({...base,options:changedShim},modelId),context);
    assert.equal(measuredEffort(selection),effort);
    assert.equal(measuredHermesContext(selection,modelId),context);
    assert.equal(measuredHermesContext({...base,options:[...options].reverse()},modelId),context);
    assert.equal(measuredHermesContext({...base,options:options.slice(0,1)},modelId),null);
    assert.equal(measuredHermesContext({...base,options:[...options,options[0]]},modelId),null);
    assert.equal(measuredHermesContext({...selection,model:"other"},modelId),null);
    const changed=hermesSelectionOptions({model:base.model,profileDigest:hash({effort,binary:"other"}),shimDigest:shim,effort});
    assert.notEqual(measuredHermesContext({...base,options:changed},modelId),context);
  }
});

it("binds two efforts on the same model to independent sessions and exam contexts", t=>{
  const dir=mkdtempSync(join(tmpdir(),"sobol-hermes-profiles-"));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  const sha=(text:string)=>createHash("sha256").update(text).digest("hex");
  const save=(file:string,text:string)=>{
    writeFileSync(join(dir,file),text,{mode:0o600});
    return sha(text);
  };
  const model="local";
  const profile=save("profile.json",JSON.stringify({
    model,effort:"low",endpoint:"http://127.0.0.1:8000/v1/chat/completions",
  }));
  const shim=save("sobol_hermes.py","synthetic fixture");
  const extra={model,effort:"high"};
  const release={commit:"0d1146454c1f98757ec420f14ab480c29dc8367e",profile,shim,profiles:[extra]};
  const pin=save("release.json",JSON.stringify(release));
  const other=sha(JSON.stringify([profile,model,"high"]));
  const id="sobol-hermes-"+other.slice(0,16);
  const primary="sobol-hermes";
  const profiles=installedHermesProfiles(dir,pin);
  assert.deepEqual([...profiles.keys()],[primary,id]);
  assert.equal(profiles.get(id)?.profileDigest,other);
  const inventory=[primary,id,"sobol-hermes-1111111111111111"].map(instanceId=>({
    instanceId,driver:"acpRegistry",enabled:true,installed:true,status:"ready",
    auth:{status:"unknown"},models:[{slug:model},{slug:"unapproved"}],
  })) as unknown as ServerProvider[];
  const installed=new Map([...profiles].map(([key,p])=>[key,{...p,tools:["read_workspace"]}] as const));
  const result=ownerProfiles(inventory,installed);
  assert.deepEqual(ownerProfiles(inventory.map(p=>({...p,driver:"opencode"})) as unknown as ServerProvider[],installed),[]);
  assert.equal(result.length,2);
  assert.equal(new Set(result.map(p=>p.modelId)).size,2);
  assert.equal(new Set(result.map(p=>p.qualification!.contextDigest)).size,2);
  assert.equal(new Set(result.map(p=>p.qualification!.toolsDigest)).size,1);
  const alt=result.find(p=>p.instanceId===id)!;
  const options=hermesSelectionOptions(profiles.get(id)!);
  const selection={instanceId:id,model,options};
  assert.equal(measuredHermesContext(selection,alt.modelId),alt.qualification!.contextDigest);
  assert.equal(measuredHermesContext({...selection,options:options.slice(0,2)},alt.modelId),null);
  const mixed=hermesSelectionOptions(profiles.get(primary)!);
  assert.equal(measuredHermesContext({...selection,options:mixed},alt.modelId),null);
  assert.equal(measuredHermesContext({...selection,instanceId:primary},alt.modelId),null);
  assert.equal(installedHermesProfiles(dir,"0".repeat(64)).size,0);
  chmodSync(join(dir,"profile.json"),0o644);
  assert.equal(installedHermesProfiles(dir,pin).size,0);
  chmodSync(join(dir,"profile.json"),0o600);
  for(const profiles of [[extra,extra],[{...extra,commandPath:"rogue"}],[{model,effort:"low"}]]){
    const changed=save("release.json",JSON.stringify({...release,profiles}));
    assert.equal(installedHermesProfiles(dir,changed).size,0);
  }
  save("release.json",JSON.stringify(release));
  save("sobol_hermes.py","replacement");
  assert.equal(installedHermesProfiles(dir,pin).size,0);
});
