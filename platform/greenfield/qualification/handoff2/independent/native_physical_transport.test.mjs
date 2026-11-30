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
