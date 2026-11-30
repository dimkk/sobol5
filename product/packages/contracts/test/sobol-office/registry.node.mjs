import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  parseSobolInput, parseSobolOutput, parseSobolResourceRead, parseSobolResourcePayload,
  parseSobolWire, parseSobolStreamMessage, canonicalSobolIntent, parseSobolJson,
  sobolOperations, sobolOperationForTool, sobolTools, encodeSobolResource, decodeSobolResource,
} from "@t3tools/contracts/sobol-office";

const oracle = new URL("../../../../../platform/greenfield/qualification/handoff2/contracts/fixtures/", import.meta.url);
const cases = (name) => JSON.parse(readFileSync(new URL(name + ".json", oracle), "utf8"));
const requests = cases("requests.valid");
const responses = cases("responses.valid");
const tools = new Map(sobolOperations.map(row => [row.operation,row]));
const input = ({operation,input}) => parseSobolInput(operation,input);
const output = ({operation,output}) => parseSobolOutput(operation,output);

test("all frozen tool declarations resolve to exactly one typed operation", () => {
  assert.equal(sobolTools.length,36);
  assert.equal(sobolOperations.filter(x=>x.kind === "query").length,15);
  assert.deepEqual(new Set(requests.map(x=>x.payload.operation)), new Set(tools.keys()));
  assert.deepEqual(new Set(responses.map(x=>x.payload.operation)), new Set(tools.keys()));
  for (const tool of sobolTools) {
    assert.equal(tools.get(sobolOperationForTool(tool.name)).mcpName, tool.name);
    assert.equal(tool.inputSchema.additionalProperties,false);
    assert.ok(tool.outputSchema.properties || tool.outputSchema.oneOf || tool.outputSchema.allOf || tool.outputSchema.$ref);
  }
  assert.equal(sobolOperationForTool("toString"),undefined);
});

for (const sample of requests) test("input/"+sample.name,()=>assert.deepEqual(input(sample.payload),sample.payload.input));
for (const sample of responses) test("output/"+sample.name,()=>assert.deepEqual(output(sample.payload),sample.payload.output));
for (const sample of cases("streams.valid")) test("stream/"+sample.name,()=>assert.deepEqual(parseSobolStreamMessage(sample.payload),sample.payload));
for (const sample of cases("resources.valid")) test("resource/"+sample.name,()=>{
  assert.equal(encodeSobolResource(sample.descriptor),sample.uri);
  assert.deepEqual(decodeSobolResource(sample.uri),sample.descriptor);
  assert.deepEqual(parseSobolResourceRead(sample.readInput),sample.descriptor);
  assert.deepEqual(parseSobolResourcePayload(sample.decodedPayload),sample.decodedPayload);
  for (const [schema, key] of Object.entries({LegacyResourceReadInput:"legacyReadInput",LegacyResourceReadResult:"legacyReadResult",ModernResourceReadInput:"modernReadInput",ModernResourceReadResult:"modernReadResult",ModernSubscriptionsListenInput:"modernListenInput",LegacyResourceSubscribeInput:"legacySubscribeInput"})) parseSobolWire(schema,sample[key]);
});
for (const sample of cases("native-wire.valid")) test("wire/"+sample.name,()=>parseSobolWire(sample.schema,sample.payload));

const parse = {request:input,response:output,stream:parseSobolStreamMessage,resource:parseSobolResourceRead,
  resourceSubscribe:(v)=>parseSobolWire("LegacyResourceSubscribeInput",v), wire:({schema,value})=>parseSobolWire(schema,value)};
for (const sample of cases("negative")) test("reject/"+sample.name,()=>assert.throws(()=>parse[sample.target](sample.payload),{name:"SobolContractError",code:sample.expectedCode}));

test("Office and native tool canonicalization match each frozen mutation digest",()=>{
  const reverse = v => Array.isArray(v) ? v.map(reverse) : v && typeof v === "object"
    ? Object.fromEntries(Object.entries(v).reverse().map(([k,item])=>[k,reverse(item)])) : v;
  const results=[];
  for (const {payload} of requests.filter(x=>tools.get(x.payload.operation).kind==="mutation")) {
    const {operation,input} = payload, name = tools.get(operation).mcpName;
    const bytes = canonicalSobolIntent(operation,input);
    assert.deepEqual(canonicalSobolIntent(sobolOperationForTool(name),reverse(input)),bytes);
    results.push({operation,intentDigest:"sha256:"+createHash("sha256").update(bytes).digest("hex")});
    const field = operation==="organization.create"?"policyRevision":"branchRevision";
    const changed=structuredClone(input); changed.expected[field]++;
    assert.notDeepEqual(canonicalSobolIntent(operation,changed),bytes);
  }
  assert.deepEqual(results,cases("canonical-intents.expected"));
});

test("ambiguous JSON command values cannot enter through the raw decoder",()=>{
  for (const raw of ['{"a":1,"a":2}','{"n":1.0}','{"n":1e3}','9007199254740992','"\\ud800"']) assert.throws(()=>parseSobolJson(raw),{code:"INVALID_ARGUMENT"});
  assert.deepEqual(parseSobolJson('{"metadata":{"n":1.5}}',true),{metadata:{n:1.5}});
  assert.throws(()=>parseSobolJson('{"x":'.padEnd(65537," ")),{code:"PAYLOAD_TOO_LARGE"});
});
