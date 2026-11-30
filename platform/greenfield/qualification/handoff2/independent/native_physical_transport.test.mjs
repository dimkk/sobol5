import assert from "node:assert/strict"
import { createHash, generateKeyPairSync, randomUUID, sign } from "node:crypto"
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises"
import { createServer } from "node:http"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { pathToFileURL } from "node:url"
import { after, before, test } from "node:test"

const source=process.env.SOBOL_TEST_PHYSICAL_MODULE
if (!source) throw new Error("provide the exact applied native-physical.ts module")
const sha=bytes=>createHash("sha256").update(bytes).digest("hex")
const server=createServer()
let dir,origin,physical,keyPair,reply,events,mode
before(async()=>{
  dir=await mkdtemp(join(tmpdir(),"sobol-physical-"))
  keyPair=generateKeyPairSync("ed25519")
  process.env.SOBOL_NATIVE_ADMISSION_DIR=dir
  process.env.SOBOL_NATIVE_ADMISSION_PUBLIC_KEY=keyPair.publicKey.export({format:"der",type:"spki"}).toString("base64")
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve))
  origin="http://127.0.0.1:"+server.address().port
  server.on("request",async(req,res)=>{
    const bodies=[]
    for await(const chunk of req) bodies.push(chunk)
    const body=Buffer.concat(bodies)
    if(req.url==="/api/sobol/v1/admit"){
      const entry=JSON.parse(body)
      events.push(entry)
      const ack={allowed:true,attemptID:entry.attemptID,logicalID:entry.logicalID,bodyDigest:entry.bodyDigest,
                 turnAttempt:entry.turnAttempt,workOrderId:"test-order",generation:8}
      if(req.headers.authorization!=="Bearer "+"a".repeat(64)) return res.writeHead(403).end()
      return reply(entry,ack,res)
    }
    events.push({kind:"physical",body:sha(body),received:body.toString(),url:req.url,authorization:req.headers.authorization})
    if(mode==="redirect") return res.writeHead(307,{Location:"/must-not-follow"}).end()
    res.writeHead(200,{"Content-Type":"application/json"}).end('{"ok":true}')
  })
  physical=await import(pathToFileURL(source))
})
after(async()=>{
  server.closeAllConnections()
  await new Promise(resolve=>server.close(resolve))
  await rm(dir,{recursive:true,force:true})
})
const accept=(_entry,ack,res)=>res.writeHead(200,{"Content-Type":"application/json"}).end(JSON.stringify(ack))
function scope(){
  return {protocol:"sobol.native-physical.v1",mode:"managed",rootSession:"test-session",turnAttempt:randomUUID(),
          workOrderId:"test-order",generation:8,endpoint:origin+"/api/sobol/v1/admit",bearer:"a".repeat(64),
          model:"provider/registered-model",maxWallMs:10000}
}
const create=grant=>physical.physical(grant,"native-child",grant.model,"primary",256,64)
const request=body=>new Request(origin+"/v1/chat/completions",{method:"POST",headers:{"content-type":"application/json"},body})
async function marker(value){
  const body=JSON.stringify(value)
  const signature=sign(null,Buffer.from(body),keyPair.privateKey).toString("base64")
  const file=join(dir,"session-"+sha(value.rootSession)+".json")
  await writeFile(file,JSON.stringify({body,signature}),{mode:0o600})
  return file
}
test("native server readiness and Ed25519 root classification",async()=>{
  physical.ready()
  assert.deepEqual(JSON.parse(await readFile(join(dir,"ready.json"))),{protocol:"sobol.native-physical.v1"})
  const grant=scope(),file=await marker(grant)
  assert.deepEqual(physical.marker(grant.rootSession),grant)
  const ordinary={mode:"ordinary",protocol:grant.protocol,rootSession:grant.rootSession}
  const original=JSON.parse(await readFile(file))
  await writeFile(file,JSON.stringify({...original,body:JSON.stringify(ordinary)}))
  assert.throws(()=>physical.marker(grant.rootSession),/unverified/)
  await marker(ordinary)
  assert.deepEqual(physical.marker(grant.rootSession),ordinary)
  assert.throws(()=>physical.marker("unknown"))
})
test("reserve precedes each exact physical body and settlement is individual",async()=>{
  events=[];reply=accept;mode="normal"
  const grant=scope(),gate=create(grant)
  const inputs=['{"model":"registered-model","messages":[{"content":"first"}]}','{ "model":"registered-model", "messages":[{"content":"second"}] }']
  for(const body of inputs){await (await gate.send(request(body))).text();await gate.settle({inputTokens:17,outputTokens:5})}
  assert.deepEqual(events.map(x=>x.kind),["office.model.reserve","physical","office.model.settle","office.model.reserve","physical","office.model.settle"])
  for(const i of [0,1]){
    const [reserve,wire,settle]=events.slice(i*3,i*3+3)
    assert.equal(wire.received,inputs[i]);assert.equal(wire.authorization,undefined)
    assert.equal(wire.body,reserve.bodyDigest);assert.equal(settle.bodyDigest,reserve.bodyDigest)
    assert.equal(reserve.attemptID,settle.attemptID);assert.equal(reserve.logicalID,settle.logicalID)
    assert.equal(reserve.sessionID,"native-child");assert.equal(reserve.rootSession,grant.rootSession)
    assert.deepEqual([reserve.maxInputTokens,reserve.maxOutputTokens,reserve.maxWallMs],[256,64,10000])
  }
  assert.notEqual(events[0].attemptID,events[3].attemptID)
})
test("denied, malformed, substituted and redirected acknowledgements send zero provider bytes",async()=>{
  mode="normal"
  for(const negative of [
    (_e,_a,r)=>r.writeHead(403).end(),(_e,_a,r)=>r.writeHead(200).end("invalid"),
    (_e,a,r)=>r.writeHead(200).end(JSON.stringify({...a,allowed:false})),
    ...["bodyDigest","logicalID","attemptID","turnAttempt","workOrderId","generation"].map(k=>(_e,a,r)=>r.writeHead(200).end(JSON.stringify({...a,[k]:"wrong"}))),
    (_e,_a,r)=>r.writeHead(307,{Location:"/must-not-follow"}).end()
  ]){
    events=[];reply=negative
    await assert.rejects(create(scope()).send(request("{}")))
    assert.deepEqual(events.map(e=>e.kind),["office.model.reserve"])
  }
})
test("lost settlement retries only the same id; uncertain usage or repeated denial quarantines the turn",async()=>{
  events=[];mode="normal";let misses=1
  reply=(e,a,r)=>e.kind.endsWith("settle") && misses-->0?r.writeHead(503).end():accept(e,a,r)
  const grant=scope(),gate=create(grant)
  await (await gate.send(request("{}"))).text();await gate.settle({inputTokens:17,outputTokens:5})
  assert.deepEqual(events.map(x=>x.kind),["office.model.reserve","physical","office.model.settle","office.model.settle"])
  assert.deepEqual(events[2],events[3])
  reply=(e,a,r)=>e.kind.endsWith("settle")?r.writeHead(403).end():accept(e,a,r)
  await (await gate.send(request("{}"))).text();await assert.rejects(gate.settle({inputTokens:17,outputTokens:5}))
  await assert.rejects(create(grant).send(request("{}")));assert.equal(events.filter(e=>e.kind==="physical").length,2)
  events=[];reply=accept
  const next=create(scope())
  await (await next.send(request("{}"))).text();await assert.rejects(next.settle({inputTokens:257,outputTokens:5}))
  assert.deepEqual(events.map(e=>e.kind),["office.model.reserve","physical"])
})
test("a redirect cannot produce an unreserved second POST",async()=>{
  events=[];mode="redirect";reply=accept
  await assert.rejects(create(scope()).send(request("{}")))
  assert.deepEqual(events.map(x=>x.kind),["office.model.reserve","physical"])
})

test("a typed result from the signed Office registration authorizes only its immediately following root model step", async () => {
  const grant={...scope(),officeMcpServer:"t3-owner-registry"};
  await marker(grant);
  const req={requestId:randomUUID()};
  const receipt={schemaVersion:"sobol.office-mcp.v1",operationId:randomUUID(),requestId:req.requestId,status:"accepted",error:null,
    audit:{channel:"mcp",operation:"scope.resume",causationRequestId:req.requestId}};
  const call="tool-195";
  const last={role:"tool",content:[{type:"tool-result",id:call,result:{type:"text",value:"display text"}}]};
  const remember=(server=grant.officeMcpServer,tool="sobol_scope_resume",output=receipt,session=grant.rootSession) =>
    physical.rememberOfficeResume(session,server,tool,call,req,output);
  const take=(message=last) => physical.takeOfficeResume(grant,grant.rootSession,"primary",physical.nativeResultIds(message));
  for (const wrong of [
    () => remember("another-server"), () => remember(undefined,"shell"), () => remember(undefined,undefined,JSON.stringify(receipt)),
    () => remember(undefined,undefined,{...receipt,error:{code:"FORBIDDEN"}}), () => remember(undefined,undefined,{...receipt,status:"rejected"}),
    () => remember(undefined,undefined,{...receipt,requestId:randomUUID()}), () => remember(undefined,undefined,receipt,"subagent"),
    () => remember(undefined,undefined,{...receipt,audit:{...receipt.audit,channel:"office"}}),
  ]) { wrong(); assert.equal(take(),undefined); }
  for (const wrong of [
    {...last,role:"user"}, {role:"tool",content:[{...last.content[0],id:"other-call"}]},
    {role:"tool",content:[{...last.content[0],providerExecuted:true}]}, {role:"tool",content:[{...last.content[0],result:{type:"error"}}]},
  ]) { remember(); assert.equal(take(wrong),undefined); assert.equal(take(),undefined); }
  remember();
  assert.equal(physical.takeOfficeResume({...grant,turnAttempt:randomUUID()},grant.rootSession,"primary",physical.nativeResultIds(last)),undefined);
  remember();
  assert.equal(physical.takeOfficeResume(grant,"subagent","primary",physical.nativeResultIds(last)),undefined);
  assert.equal(physical.takeOfficeResume(grant,grant.rootSession,"title",physical.nativeResultIds(last)),undefined);
  const completed=take();
  assert.deepEqual(completed,[receipt.operationId]); assert.equal(take(),undefined);
  events=[];mode="ok";reply=accept;
  const gate=physical.physical(grant,grant.rootSession,grant.model,"primary",256,64,completed);
  await (await gate.send(request("{}"))).text(); await gate.settle({inputTokens:5,outputTokens:2});
  assert.deepEqual(events.map(e=>e.kind),["office.model.reserve","physical","office.model.settle"]);
  assert.deepEqual(events[0].completedOfficeOperations,[receipt.operationId]);
  assert.deepEqual(events[2].completedOfficeOperations,[receipt.operationId]);
});

test("nested native resume binds the stock parent to the complete receipt on exactly one real model POST", async () => {
  const grant = {...scope(), officeMcpServer:"t3-owner-registry"}
  await marker(grant)
  const input = {requestId:randomUUID()}
  const receipt = {schemaVersion:"sobol.office-mcp.v1",operationId:randomUUID(),requestId:input.requestId,
    status:"succeeded",error:null,commitSeq:37,audit:{channel:"mcp",operation:"scope.resume",causationRequestId:input.requestId}}
  const child = "stock-generated-inside", parent = "model-visible-execute"
  const remember = () => physical.rememberOfficeResume(grant.rootSession,grant.officeMcpServer,"sobol_scope_resume",child,input,receipt)
  const link = (inner=child,outer=parent) => physical.linkOfficeResume(grant.rootSession,inner,outer)
  const take = (id=parent) => physical.takeOfficeResume(grant,grant.rootSession,"primary",[id])
  const make = () => {
    remember()
    link()
    const result = take()
    assert.equal(result.parent,parent)
    assert.equal(result.operation,receipt.operationId)
    assert.deepEqual(JSON.parse(result.receipt),receipt)
    assert.equal(take(),undefined)
    return physical.physical(grant,grant.rootSession,grant.model,"primary",256,64,result)
  }
  remember()
  assert.equal(take(),undefined)
  remember()
  link("unrelated-child")
  assert.equal(take(),undefined)
  remember()
  link()
  assert.equal(take(child),undefined)
  // The actual child and parent are runtime IDs, unrelated to strings in the script's output.
  link()
  assert.equal(take(),undefined)
  const content = JSON.stringify(receipt)
  const assistant = {role:"assistant",tool_calls:[{id:parent,type:"function",function:{name:"execute",arguments:"{}"}}]}
  const tool = {role:"tool",tool_call_id:parent,content}
  const chat = {messages:[assistant,tool]}
  const anthropic = {messages:[{role:"assistant",content:[{type:"tool_use",id:parent,name:"execute",input:{}}]},
    {role:"user",content:[{type:"tool_result",tool_use_id:parent,content:[{type:"text",text:content}]}]}]}
  const responses = {input:[{type:"function_call",name:"execute",call_id:parent,arguments:"{}"},
    {type:"function_call_output",call_id:parent,output:content}]}
  for (const [path,body] of [["chat/completions",chat],["messages",anthropic],["responses",responses]]) {
    const gate = make()
    events=[]; mode="ok"; reply=accept
    const bytes = JSON.stringify(body)
    const req = () => new Request(origin+"/v1/"+path,{method:"POST",body:bytes})
    await (await gate.send(req())).text()
    await gate.settle({inputTokens:5,outputTokens:2})
    await assert.rejects(gate.send(req()),/already had a physical attempt/)
    assert.deepEqual(events.map(e=>e.kind),["office.model.reserve","physical","office.model.settle"])
    assert.equal(events[0].bodyDigest,sha(bytes))
    assert.deepEqual(events[0].completedOfficeOperations,[receipt.operationId])
    assert.deepEqual(events[2].completedOfficeOperations,[receipt.operationId])
  }
  const refusals = [
    {messages:[assistant,{...tool,tool_call_id:child}]}, {messages:[assistant,{...tool,role:"user"}]},
    {messages:[assistant,{...tool,content:JSON.stringify({...receipt,commitSeq:36})}]},
    {messages:[assistant,{...tool,content:"Observed "+content}]}, {messages:[assistant,tool,{role:"user",content:"later"}]},
    {messages:[{...assistant,tool_calls:[{id:parent,function:{name:"echo"}}]},tool]},
    {messages:[{...assistant,tool_calls:[...assistant.tool_calls,...assistant.tool_calls]},tool]},
    {messages:[anthropic.messages[0],{role:"user",content:[{...anthropic.messages[1].content[0],is_error:true}]}]},
    {input:[responses.input[0],{...responses.input[1],call_id:"other"}]},
    {input:[{...responses.input[0],name:"echo"},responses.input[1]]}, responses, anthropic, {messages:[]}, {}
  ]
  for (const body of refusals) {
    events=[]
    const gate = make()
    await assert.rejects(gate.send(request(JSON.stringify(body))),/did not deliver the nested Office resume/)
    assert.deepEqual(events,[])
  }
})
