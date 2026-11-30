import assert from "node:assert/strict"
import {createHash} from "node:crypto"
import {createServer} from "node:http"
import {pathToFileURL} from "node:url"
import {test} from "node:test"

const {capture,record,stamp,capsule}=await import(pathToFileURL(process.env.SOBOL_NATIVE_PLAN_SOURCE))
const body={steps:[{text:"Change the worker output",verify:"Observe the result independently"}]}
const digest=createHash("sha256").update(JSON.stringify(body)).digest("hex")
async function receive(t,handler) {
  const server=createServer(async (req,res)=>{
    const chunks=[]
    for await (const chunk of req)chunks.push(chunk)
    if(req.headers.authorization!=="Bearer "+"b".repeat(64)){res.writeHead(403).end();return}
    await handler(JSON.parse(Buffer.concat(chunks)),res)
  })
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve))
  t.after(()=>new Promise(resolve=>{server.close(resolve);server.closeAllConnections()}))
  return {bearer:"b".repeat(64),rootSession:"root",turnAttempt:"turn",model:"local/test",workOrderId:"work",generation:1,
          endpoint:"http://127.0.0.1:"+server.address().port+"/api/sobol/v1/admit"}
}
const json=(res,data)=>res.writeHead(200,{"content-type":"application/json"}).end(JSON.stringify(data))
test("lost native plan ACK is reconciled against the original tool invocation",async t=>{
  const requests=[]
  const grant=await receive(t,(p,res)=>{
    requests.push(p)
    if(p.kind==="office.plan.capture")return json(res,{allowed:true,enabled:true,requiresPlan:true,context:p.context,revision:0,digest:null,steps:[]})
    if(p.kind==="office.plan.record")return res.socket.destroy()
    return json(res,{allowed:true,enabled:true,context:p.context,callID:p.callID,revision:1,digest})
  })
  const signal=AbortSignal.timeout(3000),snapshot=await capture(grant,"assistant-1",signal)
  assert.deepEqual(stamp(snapshot),{context:"assistant-1",revision:0,digest:null})
  assert.deepEqual(await record(snapshot,"call-1",body,signal),{planRevision:1,planRef:"sha256:"+digest})
  assert.deepEqual(requests.map(r=>r.kind),["office.plan.capture","office.plan.record","office.plan.receipt"])
  assert.deepEqual({...requests[1],kind:"office.plan.receipt"},requests[2])
  assert.equal(requests[2].rootSession,grant.rootSession)
})
test("physical capsule matches retained bytes and rejects a substituted digest",async t=>{
  let forged=false
  const grant=await receive(t,(p,res)=>json(res,{allowed:true,enabled:true,requiresPlan:false,context:p.context,revision:1,
    digest:forged?"0".repeat(64):digest,steps:body.steps}))
  const signal=AbortSignal.timeout(3000),snap=await capture(grant,"assistant-2",signal)
  assert.equal(stamp(snap).digest,digest)
  assert.ok(capsule(snap).includes("sha256:"+digest))
  forged=true
  await assert.rejects(capture(grant,"assistant-3",signal),/digest differs/)
})
