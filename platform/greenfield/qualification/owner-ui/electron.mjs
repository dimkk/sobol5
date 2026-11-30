// Bind the real preload, IPC sender validation and owner method to a disposable local backend.
// The pool, owner session and main-window service identify the isolated test resources.
import { createRequire } from "node:module";
import { writeFileSync,readFileSync } from "node:fs";
import { execFile } from "node:child_process";
import { join,resolve } from "node:path";

export async function runElectron({t3,tmp,exe,deps,esbuild,target,token,branch}) {
 const desktop=join(t3,"apps/desktop/src");
 const use=requireAt(deps??join(t3,"apps/desktop"));
 const clerk=use.resolve("@clerk/electron/preload");
 const preload=join(tmp,"preload.cjs"),main=join(tmp,"main.cjs");
 await esbuild.build({entryPoints:[join(desktop,"preload.ts")],bundle:true,platform:"node",format:"cjs",
   alias:{"@clerk/electron/preload":clerk},external:["electron"],outfile:preload});
 const services=["DesktopBackendPool","DesktopLocalEnvironmentAuth","ElectronWindow"];
 const servicePlugin={name:"test-environment",setup(build){
   build.onResolve({filter:/\/(DesktopBackendPool|DesktopLocalEnvironmentAuth|ElectronWindow)\.ts$/},a=>({path:a.path.match(/([^/]+)\.ts$/)[1],namespace:"environment"}));
   build.onLoad({filter:/.*/,namespace:"environment"},a=>({contents:'import * as Context from "effect/Context";export class '+a.path+' extends Context.Service()("qualification/'+a.path+'"){}',resolveDir:join(t3,"apps/desktop")}));
   build.onResolve({filter:/^@t3tools\/contracts$/},()=>({path:"owner",namespace:"owner-contract"}));
   build.onLoad({filter:/.*/,namespace:"owner-contract"},()=>({contents:'export {SobolOwnerCommand} from '+JSON.stringify(join(t3,"packages/contracts/src/sobolOwner.ts"))+';export {PRIMARY_LOCAL_ENVIRONMENT_ID} from '+JSON.stringify(join(t3,"packages/contracts/src/ipc.ts"))+';',resolveDir:t3}));
 }};
 const absolute=p=>JSON.stringify(join(desktop,p));
 const entry=`
  import {app,BrowserWindow,ipcMain} from "electron";import {writeFileSync} from "node:fs";
  import * as Effect from "effect/Effect";import * as Layer from "effect/Layer";import * as Option from "effect/Option";
  import * as Ipc from ${absolute("ipc/DesktopIpc.ts")};import {sobolOrganization} from ${absolute("ipc/methods/sobolOrganization.ts")};
  ${services.map(s=>'import {'+s+'} from "./'+s+'.ts";').join('\n')}
  app.disableHardwareAcceleration();
  ipcMain.on("desktop:take-legacy-local-storage", e=>{e.returnValue=null});
  ipcMain.on("desktop:get-primary-paste-enabled", e=>{e.returnValue=true});
  ipcMain.handle("desktop:sync-html-fullscreen",()=>{});
  globalThis.ownerObservedOps=[];
  app.whenReady().then(async()=>{
    const config=await new Promise(r=>{let data="";process.stdin.setEncoding("utf8");process.stdin.on("data",v=>data+=v);process.stdin.on("end",()=>r(JSON.parse(data)));});
    const pref={preload:${JSON.stringify(preload)},sandbox:true,contextIsolation:true,nodeIntegration:false};
    const win=new BrowserWindow({show:false,width:1000,height:940,webPreferences:pref});
    globalThis.checkForeignOwner=async()=>{
      const guest=new BrowserWindow({show:false,webPreferences:pref});
      try {await guest.loadFile(${JSON.stringify(join(tmp,"guest.html"))});
        return await guest.webContents.executeJavaScript('window.desktopBridge.sobolOrganization({op:"catalog"}).then(()=>false,()=>true)');
      } finally {guest.destroy();}
    };
    const realMain={handle:(k,fn)=>ipcMain.handle(k,(ev,raw)=>{if(ev.sender===win.webContents)globalThis.ownerObservedOps.push(raw.op);return fn(ev,raw)}),
      removeHandler:k=>ipcMain.removeHandler(k),on:(...a)=>ipcMain.on(...a),removeAllListeners:k=>ipcMain.removeAllListeners(k)};
    const pool={list:Effect.succeed([{id:"primary",currentConfig:Effect.succeed(Option.some({httpBaseUrl:new URL(config.origin)}))}])};
    const owner={getBearerToken:Effect.succeed(config.token)};
    const windows={main:Effect.succeed(Option.some(win))};
    const ipc=Ipc.layer(realMain).pipe(Layer.provide(Layer.succeed(ElectronWindow,windows)));
    await Effect.runPromise(Effect.scoped(Effect.gen(function*(){
      const registry=yield* Ipc.DesktopIpc;yield* registry.handle(sobolOrganization);
      yield* Effect.promise(()=>win.loadFile(${JSON.stringify(join(tmp,"index.html"))}));
      yield* Effect.promise(async()=>{
       const poll=async(js)=>{for(let i=0;i<300;i++){const v=await win.webContents.executeJavaScript(js);if(v)return v;await new Promise(r=>setTimeout(r,25));}throw Error("Desktop panel did not present the expected state");};
       await poll('document.querySelector("#sobol-owner-branch")?.options.length>0 && !!window.desktopBridge?.sobolOrganization');
       await win.webContents.executeJavaScript('(()=>{const s=document.querySelector("#sobol-owner-branch");s.value='+JSON.stringify(config.branch)+';s.dispatchEvent(new Event("change",{bubbles:true}));})()');
       await poll('[...document.querySelectorAll("summary")].some(el=>el.textContent.includes("keeper"))');
       const allowed=await win.webContents.executeJavaScript('window.desktopBridge.sobolOrganization({op:"catalog"}).then(r=>r.branches.length>0)');
       const malformed=await win.webContents.executeJavaScript('window.desktopBridge.sobolOrganization({op:"put"}).then(()=>false,()=>true)');
       const foreign=await globalThis.checkForeignOwner();
       if(!allowed||!malformed||!foreign)throw Error("Unexpected native IPC authorization");
       writeFileSync(${JSON.stringify(join(tmp,"electron-receipt.json"))},JSON.stringify({electron:process.versions.electron,chromium:process.versions.chrome,
         productionPreload:true,ownerMethod:true,trustedWindow:true,foreignWindowRejected:true,nonUiOperationRejected:true,visibleNativeScope:true,
         environment:"Ephemeral desktop pool, owner session and window services; production IPC implementation"}));
      });
    }).pipe(Effect.provide(ipc),Effect.provideService(DesktopBackendPool,pool),Effect.provideService(DesktopLocalEnvironmentAuth,owner))));
    app.quit();
  }).catch(e=>{console.error(e.message);app.exit(1)});
 `;
 await esbuild.build({stdin:{contents:entry,resolveDir:join(t3,"apps/desktop"),loader:"ts"},
   bundle:true,format:"cjs",platform:"node",target:"node24",external:["electron"],plugins:[servicePlugin],outfile:main,logLevel:"silent"});
 writeFileSync(join(tmp,"guest.html"),"<!doctype html><title>unprivileged window</title>");
 await new Promise((ok,fail)=>{
  const child=execFile(exe,["--headless","--ozone-platform=headless","--disable-gpu","--disable-dev-shm-usage",...(process.env.SOBOL_ELECTRON_TEST_NO_SANDBOX==="1"?["--no-sandbox"]:[]),main],
    {timeout:45000,maxBuffer:1024*1024},(err,_out,stderr)=>err?fail(new Error("Electron owner check failed: "+String(stderr).split("\n").filter(x=>/Error|error TS|TypeError|Exception|expected state/.test(x)&&!x.includes("dbus")).slice(-4).join(" ").slice(0,800))):ok());
  child.stdin.end(JSON.stringify({origin:target.origin,token,branch}));
 });
 return JSON.parse(readFileSync(join(tmp,"electron-receipt.json"),"utf8"));
}
function requireAt(dir){return createRequire(join(resolve(dir),"package.json"));}
