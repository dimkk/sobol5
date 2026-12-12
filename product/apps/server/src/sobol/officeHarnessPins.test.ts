import assert from "node:assert/strict";
import { it } from "node:test";
import { hermesSelectionOptions } from "@t3tools/provider-acp-registry/server";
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
    const source=hash({effort,binary:"first"});
    const options=hermesSelectionOptions({model:base.model,profileDigest:source,effort});
    const selection={...base,options};
    const context=hash({harness:"hermes",modelId,effort,version:1,source});
    assert.equal(measuredEffort(selection),effort);
    assert.equal(measuredHermesContext(selection,modelId),context);
    assert.equal(measuredHermesContext({...base,options:[...options].reverse()},modelId),context);
    assert.equal(measuredHermesContext({...base,options:options.slice(0,1)},modelId),null);
    assert.equal(measuredHermesContext({...base,options:[...options,options[0]]},modelId),null);
    assert.equal(measuredHermesContext({...selection,model:"other"},modelId),null);
    const changed=hermesSelectionOptions({model:base.model,profileDigest:hash({effort,binary:"other"}),effort});
    assert.notEqual(measuredHermesContext({...base,options:changed},modelId),context);
  }
});
