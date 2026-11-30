import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {resolve} from "node:path";
import {stdin} from "node:process";
import {runOfficePressure} from "./office_pressure.mjs";
import {runOfficeVisualProfile} from "./office_browser_profile.mjs";

const [driver,executablePath,outputDirectory,nodes,minutes,mode="visual"]=process.argv.slice(2);
const {chromium}=createRequire(resolve(driver,"package.json"))("playwright");
let text="";
for await(const chunk of stdin)text+=chunk;
const {origin,bootstrap}=JSON.parse(text);
assert(["127.0.0.1","localhost","[::1]"].includes(new URL(origin).hostname));
const browser=await chromium.launch({executablePath,headless:true,args:["--use-gl=angle","--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
try{
  const context=await browser.newContext({viewport:{width:1440,height:900}});
  const session=await context.request.post(origin+"/api/auth/browser-session",{data:{credential:bootstrap},maxRedirects:0});
  assert.equal(session.status(),200);assert.equal((await session.json()).authenticated,true);
  const control=await context.newPage();
  await control.goto(origin+"/api/auth/session");
  await control.evaluate(async()=>{
    const url=new URL("/ws?orchestrationProtocol=2",location.href);url.protocol="ws:";
    const ws=new WebSocket(url),pending=new Map();
    let sequence=0;
    await new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{ws.close();reject(Error("owner websocket handshake timed out"));},10000);
      ws.onopen=()=>{clearTimeout(timer);resolve();};
      ws.onerror=()=>{clearTimeout(timer);reject(Error("owner websocket handshake failed"));};
    });
    ws.onmessage=async({data})=>{
      const raw=JSON.parse(typeof data==="string"?data:await data.text());
      for(const frame of Array.isArray(raw)?raw:[raw]){
        if(frame._tag!=="Exit")continue;
        const id=String(frame.requestId),call=pending.get(id);
        if(!call)continue;
        pending.delete(id);clearTimeout(call.timer);
        if(frame.exit?._tag==="Success")call.resolve(frame.exit.value);
        else call.reject(Error("owner RPC failed at published protocol boundary"));
      }
    };
    ws.onclose=()=>{for(const call of pending.values()){clearTimeout(call.timer);call.reject(Error("owner connection was closed"));}pending.clear();};
    window.__sobolQualificationOwner=({tag,payload})=>new Promise((resolve,reject)=>{
      if(ws.readyState!==WebSocket.OPEN)return reject(Error("native owner transport disconnected"));
      const id=String(++sequence),timer=setTimeout(()=>{pending.delete(id);reject(Error("owner operation timed out"));},30000);
      pending.set(id,{resolve,reject,timer});ws.send(JSON.stringify({_tag:"Request",id,tag,payload,headers:[]}));
    });
  });
  const ownerRpc=(tag,payload)=>control.evaluate(frame=>window.__sobolQualificationOwner(frame),{tag,payload});
  const report=mode==="pressure"?await runOfficePressure({browser,context,origin,outputDirectory,ownerRpc}):
    await runOfficeVisualProfile({browser,context,origin,outputDirectory,nodes:Number(nodes),soakMinutes:Number(minutes),ownerRpc});
  console.log(JSON.stringify({profile:report.schemaVersion,hardware:report.hardware,checks:report.checks,shots:report.shots,
    keyboardToPaintMs:report.keyboardToPaintMs,interactiveDrawFps:report.interactiveDrawFps,bootReplyBytes:report.bootReplyBytes,
    maxOfficeFrameBytes:report.maxOfficeFrameBytes,heapAtStart:report.heapAtStart,soakGrowthMiB:report.soak?.delta15to120MiB}));
  assert(Object.values(report.checks).every(value=>value===true),"one or more measured bounds failed; see office-profile.json");
}finally{await browser.close();}
