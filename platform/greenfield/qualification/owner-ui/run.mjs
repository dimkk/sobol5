// Run from a finite qualification workspace. An optional native T3 origin uses an owner token on fd 0.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { createServer } from "node:http";
import { once } from "node:events";
import { randomUUID } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { mkdtempSync,writeFileSync,readFileSync,rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve,join,dirname } from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";
import {runElectron} from "./electron.mjs";

const {values:a}=parseArgs({options:{t3:{type:"string"},deps:{type:"string"},chromium:{type:"string"},electron:{type:"string"},"electron-deps":{type:"string"},origin:{type:"string"},receipt:{type:"string"},screenshot:{type:"string"}}});
if(!a.t3 || !a.deps)throw Error("--t3 and --deps are required");
const t3=resolve(a.t3),dep=createRequire(join(resolve(a.deps),"package.json"));
const esbuild=dep("esbuild"),{chromium}=dep("playwright");
const source=(p)=>import(pathToFileURL(join(t3,p)));
const tmp=mkdtempSync(join(tmpdir(),"sobol-ui-"));
const adapter=join(tmp,"owner-method.mjs");
const transportSource=join(t3,"apps/desktop/src/ipc/methods/sobolOwnerTransport.ts");
const commandSource=join(t3,"packages/contracts/src/sobolOwner.ts");
// The server-only compiled job does not install the Electron workspace's dependency links.
await esbuild.build({stdin:{contents:'export * from '+JSON.stringify(transportSource)+';import {SobolOwnerCommand} from '+JSON.stringify(commandSource)+';import * as Schema from "effect/Schema";export const decode=Schema.decodeUnknownSync(SobolOwnerCommand);',resolveDir:t3},
 alias:{"effect/Schema":dep.resolve("effect/Schema")},bundle:true,platform:"node",format:"esm",outfile:adapter});
const {localOrganizationOrigin,postOwnerOperation,decode}=await import(pathToFileURL(adapter));
const token=a.origin?readFileSync(0,"utf8").trim():randomUUID();
let fixture,browser,db;
try{
 let origin=a.origin;
 if(!origin){
   const {runOrg}=await source("apps/server/src/sobol/orgTime.ts");
   const {orgSchema}=await source("apps/server/src/sobol/orgSchema.ts");
   db=new DatabaseSync(join(tmp,"statev2.sqlite"));for(const ddl of orgSchema)db.exec(ddl);
   fixture=createServer(async(req,res)=>{
    if(req.url!=="/api/sobol/v1/organization" || req.method!=="POST" || req.headers.origin || req.headers.authorization!=="Bearer "+token){
       res.writeHead(403);res.end();return;
    }
    let text="";for await(const chunk of req)text+=chunk;
    try {const data=runOrg(db,JSON.parse(text));res.writeHead(200,{"content-type":"application/json"});res.end(JSON.stringify(data));}
    catch{res.writeHead(409);res.end();}
   }).listen(0,"127.0.0.1");await once(fixture,"listening");origin="http://127.0.0.1:"+fixture.address().port;
 }
 const target=localOrganizationOrigin(new URL(origin));
 const invoke=(command)=>postOwnerOperation(target,token,command);
 const branch="ui-"+randomUUID().slice(0,8),child=branch+"-fork";
 await invoke({op:"init",branch});
 let rev=0;
 async function put(key,kind,parent,text){
  const r=await invoke({op:"put",branch,expected:rev,request:randomUUID(),entity:{key,kind,parent,text}});rev=r.at;
 }
 await put("counsel","matryoshka",null,"Original counsel");
 await put("keeper","matryoshka","counsel","Archives");
 await put("delivery","order","keeper","Check the shipment");
 await put("criteria","criteria","delivery","Verify the count");
 const old=rev;await put("obligation","obligation","keeper","Follow up");
 // Parse and bundle the real settings, trusted IPC registry and preload entry points.
 const entries=[
   ["apps/web/src/components/settings/SettingsPanels.tsx","browser"],
   ["apps/desktop/src/ipc/DesktopIpcHandlers.ts","node"],
   ["apps/desktop/src/preload.ts","node"]
 ];
 for(const [entry,platform] of entries){
   await esbuild.build({entryPoints:[join(t3,entry)],platform,packages:"external",bundle:true,format:"esm",
     write:false,logLevel:"silent",external:["*.wasm","*.css","*.svg","*.png","*.ttf","*.woff2","*.wav","*.mp3","*.webp"]});
 }
 const panel=join(t3,"apps/web/src/components/settings/SobolOrganizationPanel.tsx");
 const build=await esbuild.build({stdin:{contents:'import React from "react";import {createRoot} from "react-dom/client";import {SobolOrganizationPanel} from '+JSON.stringify(panel)+';createRoot(document.getElementById("app")).render(<SobolOrganizationPanel send={window.desktopBridge.sobolOrganization}/>);',resolveDir:tmp,loader:"tsx"},alias:{react:dirname(dep.resolve("react/package.json")),"react-dom":dirname(dep.resolve("react-dom/package.json"))},jsx:"automatic",bundle:true,format:"iife",write:false,define:{"process.env.NODE_ENV":'"production"'}});
 // Compile the same T3 theme and component's Tailwind utilities used by the settings page.
 const themePath=join(t3,"apps/web/src/index.css");
 const tw=dep("tailwindcss");
 const compiler=await tw.compile(readFileSync(themePath,"utf8"),{base:dirname(themePath),loadStylesheet:async(id,base)=>{
   const path=id==="tailwindcss"?dep.resolve("tailwindcss/index.css"):resolve(base,id);
   return {path,base:dirname(path),content:readFileSync(path,"utf8")};
 }});
 const candidates=readFileSync(panel,"utf8").match(/[a-z][A-Za-z0-9:-]*(?:\.[0-9]+)?/g)??[];
 writeFileSync(join(tmp,"t3.css"),compiler.build(candidates));
 writeFileSync(join(tmp,"app.js"),build.outputFiles[0].contents);
 writeFileSync(join(tmp,"index.html"),'<!doctype html><meta charset="utf-8"><title>Sobol local organization</title><link rel="stylesheet" href="./t3.css"><main id="app" class="bg-background text-foreground"></main><script defer src="./app.js"></script>');
 const documentUrl=pathToFileURL(join(tmp,"index.html")).href;
 const nativeElectron=a.electron?await runElectron({t3,tmp,exe:a.electron,deps:a["electron-deps"],esbuild,target,token,branch}):undefined;
 const traffic=[];const browserRequests=[];
 browser=await chromium.launch({headless:true,...(a.chromium?{executablePath:a.chromium}:{}),args:["--disable-dev-shm-usage"]});
 const page=await browser.newPage({viewport:{width:980,height:920}});
 await page.exposeBinding("ownerCommand",async({frame},command)=>{
    if(frame!==page.mainFrame()||frame.url()!==documentUrl)throw Error("Untrusted frame");
    const safe=decode(command);traffic.push(safe);return invoke(safe);
 });
 await page.addInitScript(()=>{ window.desktopBridge={sobolOrganization:command=>window.ownerCommand(command)}; });
 page.setDefaultTimeout(15_000);page.on("pageerror", e=>console.error("Renderer error",e.message));
 page.on("request",r=>browserRequests.push(r.url()));
 await page.goto(documentUrl);
 const select=(label)=>page.getByLabel(label,{exact:true}),act=(name)=>page.getByRole("button",{name,exact:true}).click();
 const has=(key)=>page.locator("summary").filter({hasText:key});
 const count=async(n)=>{if(process.env.SOBOL_UI_TRACE)console.log("Expected rows",n);await page.waitForFunction(n=>document.querySelectorAll("summary").length===n,n);};
 await select("Branch").selectOption(branch);
 await count(5);
 await select("Scope").selectOption("self");await select("Scope root").selectOption("counsel");await count(1);
 await select("Scope").selectOption("subtree");await count(5);
 await select("Scope root").selectOption("keeper");await count(4);
 await select("Revision").fill(String(old));await act("Replay");await count(3);
 assert.match(await page.getByRole("heading",{name:/Replayed/}).textContent(),new RegExp("revision "+old));
 assert.equal(await page.getByRole("button",{name:"Pause scope",exact:true}).isDisabled(),true);
 await act("Refresh head");await count(4);
 await select("Scope").selectOption("order");await count(2);
 await put("criteria","criteria","delivery","Verify the signed count");
 await act("Pause scope");await page.getByRole("alert").getByText(/not confirmed/).waitFor();
 assert.equal((await invoke({op:"view",branch,scope:"subtree"})).paused.length,0);
 await act("Refresh head");await count(2);
 await act("Pause scope");await page.getByRole("button",{name:"Resume scope"}).waitFor();
 await page.waitForFunction(()=>[...document.querySelectorAll("button")].some(b=>b.textContent==="Resume scope"&&!b.disabled));
 await act("Resume scope");await page.waitForFunction(()=>[...document.querySelectorAll("button")].some(b=>b.textContent==="Pause scope"&&!b.disabled));
 await select("Scope").selectOption("organization");await count(5);
 await act("Create checkpoint");await page.waitForFunction(()=>[...document.querySelectorAll("option")].some(o=>/^Revision/.test(o.textContent)));
 await select("New branch name").fill(child);await act("Fork checkpoint");
 await page.waitForFunction(child=>[...document.querySelectorAll("select")][0]?.value===child,child);
 await count(5);
 rev=(await invoke({op:"view",branch,scope:"subtree"})).at;
 await put("newrecord","artifact","delivery","Accepted reference text");
 await select("Compare whole branch with").selectOption(branch);await act("Compare branches");
 await page.getByRole("region",{name:"Branch comparison"}).getByText(/newrecord/).waitFor();
 await has("criteria").click();
 const dom=await page.locator("body").innerText();
 assert.ok(!dom.includes(token));assert.ok(!page.url().includes(token));assert.ok(!browserRequests.some(u=>u.startsWith("http")));
 const storage=await page.evaluate(()=>[JSON.stringify(localStorage),JSON.stringify(sessionStorage),...document.querySelectorAll("input")].map(v=>typeof v==="string"?v:v.value));
 assert.ok(!storage.some(s=>s.includes(token)));
 assert.deepEqual(new Set(traffic.map(c=>c.op)),new Set(["catalog","view","replay","pause","resume","checkpoint","fork","compare"]));
 if(a.screenshot)await page.screenshot({path:a.screenshot});
 const receipt={status:"PASS",browser:browser.version(),nativePage:"T3 Settings SobolOrganizationPanel",transport:a.origin?"compiled T3 owner HTTP through main transport":"native SQLite orgProgram, loopback HTTP fixture through main transport",desktopBridge:"main-frame adapter under Chromium",...(nativeElectron?{nativeElectron}:{}),bundledIntegrationEntrypoints:entries.map(([file])=>file),scopes:4,replayedRevision:old,staleRevisionRejected:true,pauseResume:true,checkpointFork:true,observedBranchDifference:true,persistedRendererCredentials:0,rendererHttpRequests:0};
 if(a.receipt)writeFileSync(a.receipt,JSON.stringify(receipt,null,2)+"\n");console.log(JSON.stringify(receipt));
}finally{await browser?.close();if(fixture){fixture.closeAllConnections();fixture.close();}db?.close();rmSync(tmp,{recursive:true,force:true});}
