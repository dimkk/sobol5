import assert from "node:assert/strict";
import {createHash,randomUUID} from "node:crypto";
import {mkdir,readFile,writeFile} from "node:fs/promises";
import {cpus,totalmem,platform,release,arch} from "node:os";
import {join} from "node:path";
import {setTimeout as sleep} from "node:timers/promises";

const clock=()=>process.hrtime.bigint();
const ms=(a,b)=>Number(b-a)/1e6;
const sha=data=>createHash("sha256").update(data).digest("hex");
const statistics=(values)=>{
  const sorted=[...values].sort((a,b)=>a-b);
  const rank=q=>sorted.length?sorted[Math.ceil(sorted.length*q)-1]:null;
  return {count:sorted.length,min:sorted[0]??null,p50:rank(.5),p95:rank(.95),p99:rank(.99),max:sorted.at(-1)??null};
};
function address(origin,scope,search={}){
  const url=new URL("/office/"+encodeURIComponent(scope.organizationId),origin);
  url.searchParams.set("branch",scope.branchId);
  for(const [name,value] of Object.entries({root:scope.rootId,...search}))if(value!=null)url.searchParams.set(name,String(value));
  return url.href;
}
async function output(dir,name,data){
  await mkdir(dir,{recursive:true});
  await writeFile(join(dir,name),JSON.stringify(data,null,2)+"\n");
}
export function watchSocket(page){
  const metrics={opened:0,closed:0,officeRequests:0,observeRequests:0,bytes:[],maxFrameBytes:0,bootReplyBytes:0,ready:false,queryMs:[]};
  page.on("websocket",socket=>{
    if(new URL(socket.url()).pathname!=="/ws")return;
    metrics.opened++;
    const pending=new Map();
    function packets(payload){
      try{const b=typeof payload==="string"?payload:payload.toString();const v=JSON.parse(b);return Array.isArray(v)?v:[v];}catch{return [];}
    }
    socket.on("framesent",({payload})=>{
      for(const msg of packets(payload))if(msg?._tag==="Request"&&["sobol.officeQuery","sobol.officeCommand","sobol.officeObserve"].includes(msg.tag)){
        pending.set(String(msg.id),{tag:msg.tag,at:clock()});metrics.officeRequests++;
        if(msg.tag==="sobol.officeObserve")metrics.observeRequests++;
      }
    });
    socket.on("framereceived",({payload})=>{
      const messages=packets(payload),bytes=Buffer.byteLength(payload);
      const relevant=messages.filter(m=>pending.has(String(m?.requestId)));
      if(!relevant.length)return;
      metrics.maxFrameBytes=Math.max(metrics.maxFrameBytes,bytes);
      if(metrics.bytes.length<20000)metrics.bytes.push(bytes);
      if(!metrics.ready)metrics.bootReplyBytes+=bytes;
      for(const message of relevant){
        const key=String(message.requestId),request=pending.get(key);
        if(message._tag==="Exit"){
          if(request?.tag==="sobol.officeQuery"&&metrics.queryMs.length<5000)metrics.queryMs.push(ms(request.at,clock()));
          pending.delete(key);
        }
      }
    });
    socket.on("close",()=>{metrics.closed++;pending.clear();});
  });
  return metrics;
}
async function observeTable(page){
  const seen=new Map();
  const name="__sobolObserved"+randomUUID().replaceAll("-","");
  await page.exposeFunction(name,({seq,ids})=>{
    if(!Number.isSafeInteger(seq)||seq<0)return;
    const at=clock();
    for(const id of ids)if(!seen.has(id))seen.set(id,{seq,at});
  });
  await page.evaluate(name=>{
    const check=()=>{
      const value=document.querySelector('[data-testid="office-commit"]')?.textContent;
      if(!value||!/^\d+$/.test(value))return;
      const ids=[...document.querySelectorAll("main table tbody tr td:first-child small")].map(n=>n.textContent);
      void window[name]({seq:Number(value),ids}).catch(()=>{});
    };
    const observer=new MutationObserver(check);
    observer.observe(document.querySelector("main")??document.body,{subtree:true,characterData:true,childList:true});
    check();
  },name);
  return seen;
}

/** Starts before the external MCP command. The separate browser context has its own real socket and reconnect lifecycle. */
export async function startOfficeProfile({browser,context,page,scope,origin,outputDirectory}){
  const replica=await browser.newContext({storageState:await context.storageState(),viewport:{width:1440,height:900}});
  let broken=false;
  const connections=[];
  await replica.routeWebSocket(/\/ws(?:\?|$)/,route=>{
    if(broken){void route.close({code:1012,reason:"qualification connection unavailable"});return;}
    const server=route.connectToServer();connections.push({route,server});
  });
  const mirror=await replica.newPage(),wire=watchSocket(mirror);
  const report={profile:"installed-office-fanout.v1",browser:browser.version(),clock:"host CLOCK_MONOTONIC nanoseconds; browser observations cross a Playwright binding",writes:[],reconnect:null};
  try{
    await mirror.goto(address(origin,scope,{view:"table"}));
    await mirror.getByRole("table").first().waitFor();
    const [left,right]=await Promise.all([observeTable(page),observeTable(mirror)]);
    wire.ready=true;
    return {
      async observedExternal({writeSeq,orderId,startedNs,acknowledgedNs}){
        assert(orderId,"external native result id is needed to time its visible row");
        const start=BigInt(startedNs),ack=BigInt(acknowledgedNs);
        for(const [tab,samples] of [[page,left],[mirror,right]]){
          await tab.getByText(orderId,{exact:true}).first().waitFor({timeout:15000});
          const deadline=clock()+15_000_000_000n;
          while(!samples.has(orderId)&&clock()<deadline)await sleep(10);
          const rendered=samples.get(orderId);assert(rendered&&rendered.seq>=writeSeq,"visible row lacked committed position");
          const elapsed=ms(start,rendered.at);assert(elapsed>=0,"incompatible host monotonic clocks");
          report.writes.push({writeSeq,observedSeq:rendered.seq,submitToVisibleMs:elapsed,ackToVisibleMs:ms(ack,rendered.at),submitToAckMs:ms(start,ack)});
        }
        broken=true;
        for(const {route,server} of connections.splice(0))await Promise.allSettled([server.close({code:1012}),route.close({code:1012})]);
      },
      async finish({pausedSeq}){
        const start=clock();broken=false;
        await mirror.waitForFunction(seq=>Number(document.querySelector('[data-testid="office-commit"]')?.textContent)>=seq,pausedSeq,{timeout:20000});
        report.reconnect={pausedSeq,elapsedMs:ms(start,clock())};
        report.latency=statistics(report.writes.map(x=>x.submitToVisibleMs));
        report.nativeStreamSubscriptions=wire.observeRequests;
        report.limits={localCommitToVisibleMs:1000,reconnectMs:5000,maxWireBytes:65536};
        report.observedWithinBudgets=report.latency.p95<=1000&&report.reconnect.elapsedMs<=5000&&wire.maxFrameBytes<=65536&&wire.observeRequests>=1;
        report.maxWireBytes=wire.maxFrameBytes;
        await output(outputDirectory,"office-fanout.json",report);
        return report;
      },
      close:()=>replica.close(),
    };
  }catch(error){await replica.close();throw error;}
}

function instrumentRenderer(){
  const metrics={draws:0,inputToPaint:[],latestInput:0,submitted:0,drawTimes:null};
  window.__sobolRendererTiming=metrics;
  for(const event of ["keydown","pointerup"])window.addEventListener(event,()=>{metrics.latestInput=performance.now();},{capture:true});
  const proto=globalThis.WebGL2RenderingContext?.prototype;
  if(!proto)return;
  const original=proto.drawArraysInstanced;
  proto.drawArraysInstanced=function(...args){
    const result=Reflect.apply(original,this,args);
    metrics.draws++;
    if(metrics.drawTimes&&metrics.drawTimes.length<5000)metrics.drawTimes.push(performance.now());
    const input=metrics.latestInput;
    if(input>metrics.submitted){
      metrics.submitted=input;
      requestAnimationFrame(()=>{if(metrics.inputToPaint.length<5000)metrics.inputToPaint.push(performance.now()-input);});
    }
    return result;
  };
}
async function rpcCall(raw,op,input,write=false){
  const value=await raw(write?"sobol.officeCommand":"sobol.officeQuery",{operation:op,input});
  const envelope=value?._tag==="Success"?value.value:value;
  if(envelope?._tag==="Failure")throw Error("Native RPC failed for "+op);
  if(envelope?.error)throw Error(op+" "+envelope.error.code+" "+envelope.error.detail);
  if(write)assert.equal(envelope?.status,"succeeded",op+" requires a successful durable receipt");
  return envelope;
}
export async function seedOffice(raw,baseScope,count){
  assert(Number.isInteger(count)&&count>=4&&count<=500);
  const point={mode:"live"},query=(op,scope,args={})=>rpcCall(raw,op,{scope,readPoint:point,args});
  const policyRevision=baseScope?(await query("capabilities.get",baseScope)).data.policyRevision:1;
  const body=JSON.stringify({seed:4387,role:"qualification",instruction:"Report the seeded workstation identity."});
  const definitionRef={id:"office-profile-4387",digest:"sha256:"+sha(body)};
  const created=await rpcCall(raw,"organization.create",{requestId:randomUUID(),expected:{policyRevision},
    args:{name:"Office qualification 4387",advisorDefinitionRef:definitionRef,initialState:"paused"}},true);
  const scope=created.resultRef.scope,org=await query("organization.get",scope);
  const orgId=org.data.entities.find(e=>e.kind==="organization"&&e.parentId===null)?.id;
  assert(orgId&&org.data.advisorId);
  const branches=await rpcCall(raw,"branches.list",{scope,readPoint:point,args:{},page:{limit:200}});
  const current=branches.data.items.find(b=>b.id===scope.branchId);assert(current);
  let expected={branchRevision:org.readPoint.branchRevision,activationGeneration:current.activationGeneration,policyRevision:current.policyRevision};
  const witness=[],workers=[];
  async function change(args){
    const before=clock();
    const receipt=await rpcCall(raw,"structure.change",{scope,expected,requestId:randomUUID(),args},true);
    expected={...expected,branchRevision:receipt.branchRevision};
    witness.push({operation:args.action,commitSeq:receipt.commitSeq,branchRevision:receipt.branchRevision,latencyMs:ms(before,clock())});
    return receipt.resultRef.id;
  }
  const person=(parentId,name)=>change({action:"create_matryoshka",parentId,name,definitionRef});
  const guardian=await person(orgId,"Хранитель 4387");
  await change({action:"assign_role",entityId:guardian,role:"guardian"});
  const module=await change({action:"create_module",parentId:orgId,name:"Исследования 4387",guardianId:guardian});
  const nested=await change({action:"create_module",parentId:module,name:"Вложенный модуль 4387",guardianId:guardian});
  const modules=[module,nested];
  if(count>=50){
    for(let i=2;i<10;i++)modules.push(await change({action:"create_module",parentId:i%2?modules[i-1]:orgId,
      name:"Отдел "+i+" · 4387",guardianId:guardian}));
  }
  const deep=await person(nested,"Архивист 4387");
  await change({action:"deactivate",entityId:deep,reason:"Сохранить постоянное рабочее место в историческом срезе."});
  // Native pause may advance activationGeneration independently of the branch revision.
  const afterPause=await rpcCall(raw,"branches.list",{scope,readPoint:point,args:{},page:{limit:200}});
  const activeBranch=afterPause.data.items.find(b=>b.id===scope.branchId);assert(activeBranch);
  expected={branchRevision:expected.branchRevision,activationGeneration:activeBranch.activationGeneration,policyRevision:activeBranch.policyRevision};
  // Count permanent identities, including the advisor, guardian and deep inactive worker.
  for(let i=3;i<count;i++)workers.push(await person(i<3+modules.length?modules[i-3]:orgId,"Рабочее место "+i.toString().padStart(3,"0")));
  return {scope,orgId,module,nested,modules,deep,guardian,workers,advisor:org.data.advisorId,last:expected,seed:4387,definitionRef,
    mutationCount:witness.length,seedCommandMs:statistics(witness.map(r=>r.latencyMs)),lastCommitSeq:witness.at(-1).commitSeq};
}

/** Runs against an installed localhost product. The caller supplies its authenticated native owner transport. */
export async function runOfficeVisualProfile({browser,context,origin,scope=null,ownerRpc,outputDirectory,nodes=500,soakMinutes=0,referenceManifest=null,targetSource=null}){
  assert(["127.0.0.1","localhost","[::1]"].includes(new URL(origin).hostname),"Run against the isolated installed receiver.");
  assert([0,120].includes(soakMinutes),"A full heap soak is exactly 120 real minutes.");
  await mkdir(outputDirectory,{recursive:true});
  const seedStarted=clock(),fixture=await seedOffice(ownerRpc,scope,nodes),dataset=fixture.scope;
  await output(outputDirectory,"office-seed.json",{...fixture,elapsedMs:ms(seedStarted,clock())});
  const runner=await browser.newContext({storageState:await context.storageState(),viewport:{width:1440,height:900},deviceScaleFactor:1});
  await runner.addInitScript(instrumentRenderer);
  const page=await runner.newPage(),wire=watchSocket(page),shots=[],checks={},readSamples=[];
  const report={schemaVersion:"sobol.office-browser-profile.v1",seed:fixture.seed,nodes,scope:dataset,readPoint:fixture.lastCommitSeq,hardware:{
    os:platform()+" "+release(),arch:arch(),cpu:cpus()[0]?.model,logicalCpus:cpus().length,ramBytes:totalmem(),
    browser:browser.version(),viewport:{width:1440,height:900},deviceScaleFactor:1,network:"isolated host loopback",gpu:null
  },limits:{responseFrameBytes:65536,assembledInitialBytes:512*1024,inputP95Ms:150,visibleFps:30,heapMiB:350,heapGrowthMiB:30},shots,checks};
  let finishTrace=null;
  const refs=referenceManifest?JSON.parse(await readFile(referenceManifest,"utf8")):null;
  async function capture(name){
    await page.evaluate(mark=>performance.mark("office."+mark),name);
    const path=join(outputDirectory,name+".png");
    const bytes=await page.screenshot({path,animations:"disabled"});
    const expected=refs?.sha256?.[name]??null,digest=sha(bytes);
    shots.push({name,file:name+".png",sha256:digest,viewport:page.viewportSize(),expectedSha256:expected,
      approval:expected?(expected===digest?"matches-reviewed-baseline":"differs-from-reviewed-baseline"):"awaiting-independent-visual-review"});
  }
  const go=async(root,view="space",cut)=>{
    await page.goto(address(origin,{...dataset,rootId:root},{view,cut}));
    await page.getByRole("heading",{name:"Соболь Office",exact:true}).waitFor();
    await page.waitForFunction(()=>/^\d+$/.test(document.querySelector('[data-testid="office-commit"]')?.textContent??""));
  };
  const space=()=>page.getByRole("region",{name:"Пространство Claw3D"});
  const button=name=>page.getByRole("button",{name,exact:true});
  async function loadAll(){
    const more=button("Показать ещё");
    while(await more.isVisible()){
      const rows=await page.locator("main table tbody tr").count();
      await more.click();
      await page.waitForFunction(n=>document.querySelectorAll("main table tbody tr").length>n,rows);
    }
  }
  async function heap(cdp){
    await cdp.send("HeapProfiler.collectGarbage");
    const data=await cdp.send("Runtime.getHeapUsage");
    return {usedMiB:data.usedSize/1048576,embedderMiB:(data.embedderHeapUsedSize??0)/1048576,
      backingMiB:(data.backingStorageSize??0)/1048576,wsOpen:wire.opened-wire.closed};
  }
  try{
    await go(null,"table");
    wire.ready=true;
    report.bootReplyBytes=wire.bootReplyBytes;
    await loadAll();
    const table=page.getByRole("table").first();
    const canonicalCount=await table.locator("tbody tr").count();
    assert(canonicalCount>=nodes,"installed projection lost permanent entities past page 200");
    await button("Пространство").click();
    await space().locator("canvas").waitFor();
    await page.waitForFunction(()=>window.__sobolRendererTiming?.draws>0);
    report.hardware.gpu=await page.evaluate(()=>{
      const g=document.querySelector("canvas[aria-label='Рабочие места матрёшек']").getContext("webgl2");
      const ext=g.getExtension("WEBGL_debug_renderer_info");
      return {renderer:g.getParameter(ext?ext.UNMASKED_RENDERER_WEBGL:g.RENDERER),version:g.getParameter(g.VERSION),
        dpr:devicePixelRatio,deviceMemoryGiB:navigator.deviceMemory??null,hardwareConcurrency:navigator.hardwareConcurrency};
    });
    await capture("L1-desktop");
    await button("Граф").click();await page.getByRole("list",{name:"Организационные связи"}).waitFor();
    await capture("L1-graph");await button("Таблица").click();await capture("L1-table");await button("Пространство").click();
    await space().locator("canvas").waitFor();
    const camera=button("Повернуть вправо");
    await camera.focus();
    const start=await page.evaluate(()=>window.__sobolRendererTiming.inputToPaint.length);
    for(let i=0;i<40;i++){
      await camera.press("Enter");
      await page.waitForFunction(n=>window.__sobolRendererTiming.inputToPaint.length>n,start+i);
    }
    const measured=await page.evaluate(s=>window.__sobolRendererTiming.inputToPaint.slice(s),start);
    report.keyboardToPaintMs=statistics(measured);
    checks.realCameraUpdates=measured.length===40;
    checks.input=report.keyboardToPaintMs.p95<=report.limits.inputP95Ms;
    // Collect actual native draw submissions during real pointer input on the installed dense scene.
    const rectangle=await space().locator("canvas").boundingBox();assert(rectangle);
    const x=rectangle.x+rectangle.width/2,y=rectangle.y+rectangle.height/2;
    await page.mouse.move(x,y);await page.mouse.down();
    await page.evaluate(()=>{window.__sobolRendererTiming.drawTimes=[];});
    for(let i=0;i<4;i++){
      await page.mouse.move(x+(i%2?-1:1)*Math.min(90,rectangle.width/4),y,{steps:35});
    }
    await page.mouse.up();
    const draws=await page.evaluate(()=>{const m=window.__sobolRendererTiming,d=m.drawTimes;m.drawTimes=null;return d;});
    report.interactiveDrawIntervalsMs=statistics(draws.slice(1).map((at,i)=>at-draws[i]));
    report.interactiveDrawFps=draws.length>2?(draws.length-1)*1000/(draws.at(-1)-draws[0]):null;
    checks.interactiveCamera=report.interactiveDrawFps!==null&&report.interactiveDrawFps>=30;
    // Browser refresh intervals are reported independently of actual GL draw submissions.
    report.frameIntervalsMs=await page.evaluate(async()=>{
      const deltas=[],begin=performance.now();let last=begin;
      return await new Promise(resolve=>{const frame=now=>{if(last!==begin)deltas.push(now-last);last=now;
        if(now-begin<2000)requestAnimationFrame(frame);else resolve(deltas);};requestAnimationFrame(frame);});
    }).then(statistics);
    report.refreshFps=1000/report.frameIntervalsMs.p50;
    report.hardware.visibleState=await page.evaluate(()=>document.visibilityState);
    await page.emulateMedia({reducedMotion:"reduce"});
    const initialDraws=await page.evaluate(()=>window.__sobolRendererTiming.draws);
    await sleep(1000);
    const finalDraws=await page.evaluate(()=>window.__sobolRendererTiming.draws);
    checks.reducedMotionIdle=initialDraws===finalDraws;
    await go(fixture.module);await page.getByRole("heading",{name:"L2 · Модуль",exact:true}).waitFor();await space().locator("canvas").waitFor();await capture("L2-module");
    await go(fixture.nested);await page.getByRole("heading",{name:"L2 · Модуль",exact:true}).waitFor();
    await go(fixture.deep);await page.getByRole("heading",{name:"L3 · Рабочее место",exact:true}).waitFor();
    await space().locator("canvas").waitFor();await capture("L3-desktop");
    await button("Таблица").click();await table.getByText(fixture.deep,{exact:true}).waitFor();
    assert((await table.innerText()).includes("idle"),"inactive native worker was lost at L3");
    await capture("L3-inactive");checks.recursiveInactive=true;
    // Save a native Chromium timeline without network packets, cookies or application payloads.
    const trace=await runner.newCDPSession(page),traceEvents=[],traceLabels=new Set(["Paint","Layout","Commit","DrawFrame","BeginFrame","EventDispatch"]);
    let dropped=0;
    trace.on("Tracing.dataCollected",({value})=>{
      for(const e of value){
        if(!traceLabels.has(e.name)&&!/^office\.[A-Za-z0-9-]+$/.test(e.name))continue;
        if(traceEvents.length>=100000){dropped++;continue;}
        traceEvents.push({cat:e.name.startsWith("office.")?"blink.user_timing":"devtools.timeline",name:e.name,ph:e.ph,ts:e.ts,
          ...(Number.isFinite(e.dur)?{dur:e.dur}:{}),pid:e.pid,tid:e.tid});
      }
    });
    await trace.send("Tracing.start",{categories:"devtools.timeline,blink.user_timing,benchmark",transferMode:"ReportEvents"});
    finishTrace=async()=>{
      const complete=new Promise(resolve=>trace.once("Tracing.tracingComplete",resolve));
      await trace.send("Tracing.end");await complete;await trace.detach();
      await output(outputDirectory,"office-chromium-trace.json",{traceEvents,dropped});
      report.trace={file:"office-chromium-trace.json",stored:traceEvents.length,dropped};finishTrace=null;
    };
    await go(null,"space",fixture.lastCommitSeq);
    await button("История").click();await capture("historical-time");
    const replay=button("Воспроизвести выборку");
    await page.waitForFunction(()=>[...document.querySelectorAll("button")].some(b=>b.textContent==="Воспроизвести выборку"&&!b.disabled));
    await page.getByLabel("Скорость",{exact:true}).selectOption("10");
    await replay.click();await button("Остановить воспроизведение").waitFor();
    await capture("historical-replay");
    if(await button("Остановить воспроизведение").isVisible())await button("Остановить воспроизведение").click();
    await go(null,"space",fixture.lastCommitSeq);await button("История").click();
    await button("Создать точку выбранного среза").click();
    await page.getByRole("textbox",{name:"Метка точки",exact:true}).fill("VIS-03 · исходный срез");
    await button("Проверить команду").click();await capture("historical-checkpoint");await button("Подтвердить").click();
    await button("Создать приостановленную ветвь").click();
    await page.getByRole("textbox",{name:"Название",exact:true}).fill("VIS-03 · проверка ревизии");
    await button("Проверить команду").click();await capture("staged-fork");
    const current=await rpcCall(ownerRpc,"branches.list",{scope:dataset,readPoint:{mode:"live"},args:{},page:{limit:200}});
    const predecessor=current.data.items.find(b=>b.id===dataset.branchId);assert(predecessor);
    const head=await rpcCall(ownerRpc,"organization.get",{scope:dataset,readPoint:{mode:"live"},args:{},page:{limit:1}});
    const moved=await rpcCall(ownerRpc,"structure.change",{scope:dataset,requestId:randomUUID(),
      expected:{branchRevision:head.readPoint.branchRevision,policyRevision:predecessor.policyRevision,activationGeneration:predecessor.activationGeneration},
      args:{action:"move",entityId:fixture.workers.at(-1),newParentId:fixture.nested}},true);
    assert.equal(moved.status,"succeeded");
    await button("Подтвердить").click();
    await page.getByRole("status",{name:"Квитанция"}).filter({hasText:"STALE_REVISION"}).first().waitFor();
    await capture("refused-fork");checks.staleForkRejected=true;
    await finishTrace();
    await go(null,"space");
    await page.setViewportSize({width:390,height:844});
    const canvas=space().locator("canvas");await canvas.waitFor();
    await canvas.evaluate(el=>{const ext=el.getContext("webgl2").getExtension("WEBGL_lose_context");if(!ext)throw Error("missing context loss");ext.loseContext();});
    await page.getByText("WebGL недоступен. Открыта таблица.",{exact:true}).waitFor();
    const mobile=await page.evaluate(()=>({main:document.querySelector("main").getBoundingClientRect().width,viewport:innerWidth,
      horizontalOverflow:document.documentElement.scrollWidth>innerWidth,canonicalRows:document.querySelectorAll("main table tbody tr").length}));
    report.mobile=mobile;checks.mobileFallback=mobile.canonicalRows>0&&!mobile.horizontalOverflow;
    await capture("mobile-reduced-2D");
    await page.setViewportSize({width:1440,height:900});
    for(let i=0;i<20;i++){
      const before=clock();
      const out=await rpcCall(ownerRpc,"organization.get",{scope:dataset,readPoint:{mode:"at",branchId:dataset.branchId,commitSeq:fixture.lastCommitSeq},args:{includeInactive:true},page:{limit:200}});
      readSamples.push({ms:ms(before,clock()),bytes:Buffer.byteLength(JSON.stringify(out)),items:out.page.returned});
    }
    report.fixedReadMs=statistics(readSamples.map(x=>x.ms));
    report.fixedReadBytes=statistics(readSamples.map(x=>x.bytes));
    report.maxOfficeFrameBytes=wire.maxFrameBytes;
    report.browserRpcMs=statistics(wire.queryMs);
    report.browserFrameBytes=statistics(wire.bytes);
    checks.wire=wire.maxFrameBytes>0&&wire.maxFrameBytes<=65536&&report.fixedReadBytes.max<=65536;
    checks.boot=wire.bootReplyBytes>0&&wire.bootReplyBytes<=512*1024;
    if(targetSource)await targetSource({page,capture});
    report.usability={status:"awaiting-independent-operators",participants:0,observations:0};
    const cdp=await runner.newCDPSession(page);
    await go(null,"table");await loadAll();await button("Пространство").click();await space().locator("canvas").waitFor();
    report.heapDataset={entities:canonicalCount,permanent:nodes};
    report.heapAtStart=await heap(cdp);checks.heap=report.heapAtStart.usedMiB<=350;
    if(soakMinutes===120){
      const samples=[],start=clock();
      for(let n=1;n<=120;n++){
        const until=start+BigInt(n)*60_000_000_000n;
        await sleep(Math.max(0,ms(clock(),until)));
        await button(n%2?"Повернуть вправо":"Повернуть влево").click();
        const sample={minute:n,elapsedSeconds:ms(start,clock())/1000,...await heap(cdp)};samples.push(sample);
        if(n===15||n%10===0)await output(outputDirectory,"office-heap-progress.json",{samples,hardware:report.hardware});
      }
      report.soak={minutes:120,samples,delta15to120MiB:samples.at(-1).usedMiB-samples[14].usedMiB};
      checks.soakHeap=samples.every(s=>s.usedMiB<=350)&&report.soak.delta15to120MiB<=30;
    }
    return report;
  }finally{
    if(finishTrace)await finishTrace();
    await output(outputDirectory,"office-profile.json",report);
    await runner.close();
  }
}
