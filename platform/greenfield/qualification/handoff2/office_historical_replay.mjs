import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {mkdir,writeFile} from "node:fs/promises";
import {join} from "node:path";

const digest=v=>createHash("sha256").update(v).digest("hex");
const sort=items=>[...items].sort((a,b)=>a.id.localeCompare(b.id));
const compareFields=e=>({id:e.id,parentId:e.parentId,kind:e.kind,role:e.role,title:e.title,executionState:e.executionState});
function visible(nodes,root,advisor){
  const org=nodes.filter(n=>["organization","matryoshka"].includes(n.kind));
  if(root)return org.filter(n=>n.id===root||n.parentId===root);
  const present=new Set(org.map(n=>n.id)),roots=new Set(org.filter(n=>n.kind==="organization"&&n.parentId===null).map(n=>n.id));
  return org.filter(n=>n.id===advisor||n.parentId===null||n.parentId===advisor||roots.has(n.parentId)||!present.has(n.parentId));
}

/** Verify the same independently supplied fixed organization through its native UI and signed-in query surface. */
export async function captureHistoricalReplay({browser,context,origin,scope,studyMember,at,expectedNodes,outputDirectory,ownerRpc}){
  assert(Number.isSafeInteger(at)&&at>=0&&Array.isArray(expectedNodes)&&expectedNodes.length>0);
  await mkdir(outputDirectory,{recursive:true});
  const independent=await browser.newContext({storageState:await context.storageState(),viewport:{width:1440,height:900},deviceScaleFactor:1});
  await independent.addInitScript(()=>{
    window.__officeHistoricalDraws=0;
    const proto=globalThis.WebGL2RenderingContext?.prototype;
    if(!proto)return;
    const original=proto.drawArraysInstanced;
    proto.drawArraysInstanced=function(...args){
      const outcome=original.apply(this,args);
      if(args[2]>0&&args[3]>0)window.__officeHistoricalDraws++;
      return outcome;
    };
  });
  const page=await independent.newPage(),report={schema:"sobol.office-historical-replay.v1",scope,studyMember,at,levels:[],speeds:[],shots:[]};
  const button=name=>page.getByRole("button",{name,exact:true});
  const graph=page.getByRole("list",{name:"Организационные связи"});
  const table=page.getByRole("table").first(),space=page.getByRole("region",{name:"Пространство Claw3D"});
  const cut={mode:"at",branchId:scope.branchId,commitSeq:at};
  async function query(root,seq){
    let cursor=null,advisor,all=[];
    do{
      const v=await ownerRpc("sobol.officeQuery",{operation:"organization.get",input:{scope:{...scope,rootId:root},readPoint:{...cut,commitSeq:seq},
        args:{includeInactive:true},page:{limit:75,cursor}}});
      assert(v.data?.entities&&v.readPoint.commitSeq===seq,JSON.stringify(v.error??"unresolved canonical read"));
      advisor=v.data.advisorId;all.push(...v.data.entities);cursor=v.page.nextCursor;
    }while(cursor);
    assert.equal(new Set(all.map(e=>e.id)).size,all.length);return {all:sort(all),advisor};
  }
  function coordinate(root,seq){
    const u=new URL("/office/"+encodeURIComponent(scope.organizationId),origin);u.searchParams.set("branch",scope.branchId);
    u.searchParams.set("cut",String(seq));u.searchParams.set("view","space");u.searchParams.set("selected",studyMember);
    if(root)u.searchParams.set("root",root);return u.href;
  }
  async function stationary(root,seq){
    const u=new URL(page.url());assert.equal(u.searchParams.get("branch"),scope.branchId);
    assert.equal(u.searchParams.get("root"),root);assert.equal(u.searchParams.get("selected"),studyMember);
    assert.equal(u.searchParams.get("cut"),String(seq));
    await page.waitForFunction(n=>document.querySelector('[data-testid="office-commit"]')?.textContent===String(n),seq);
  }
  async function shot(name){
    const file="replay-"+name+".png",bytes=await page.screenshot({path:join(outputDirectory,file),animations:"disabled"});
    report.shots.push({name:"replay-"+name,file,sha256:digest(bytes)});
  }
  async function visibleRoomKeys(expected){
    const pins=space.locator("button.so-pin");
    for(let n=0;n<12&&await pins.count()<expected.length;n++)await button("Приблизить").click();
    const found=await pins.evaluateAll(all=>all.map(x=>({id:x.title,title:x.textContent})).sort((a,b)=>a.id.localeCompare(b.id)));
    assert.deepEqual(found,sort(expected).map(e=>({id:e.id,title:e.title})));
    const drawn=await space.locator("canvas").evaluate(c=>({draws:window.__officeHistoricalDraws,webgl:!!c.getContext("webgl2")}));
    assert(drawn.webgl&&drawn.draws>0);return {rooms:found,drawn};
  }
  async function verifyLevel(root,label){
    const full=await query(root,at),members=visible(full.all,root,full.advisor);
    await page.goto(coordinate(root,at));await page.getByRole("heading",{name:new RegExp("^"+label+" ·")}).waitFor();
    await stationary(root,at);await space.locator("canvas").waitFor();
    const first=await visibleRoomKeys(members);await shot(label+"-3d");
    await button("Граф").click();await graph.waitFor();
    const edges=await graph.locator("li").evaluateAll(nodes=>nodes.map(e=>({id:e.dataset.entityId,parentId:e.dataset.parentId||null,
      title:e.querySelector("button")?.textContent})).sort((a,b)=>a.id.localeCompare(b.id)));
    assert.deepEqual(edges,sort(members).map(e=>({id:e.id,parentId:e.parentId,title:e.title})));
    await stationary(root,at);await shot(label+"-graph");
    await button("Таблица").click();await table.waitFor();
    while(await button("Показать ещё").isVisible()){
      const initial=await table.locator("tbody tr").count();await button("Показать ещё").click();
      await page.waitForFunction(n=>document.querySelectorAll("main table tbody tr").length>n,initial);
    }
    const rows=await table.locator("tbody tr").evaluateAll(tr=>tr.map(row=>({id:row.querySelector("td small")?.textContent,
      title:row.querySelector("td button")?.textContent,role:row.cells[1].textContent,state:row.cells[2].textContent,selected:row.getAttribute("aria-selected")==="true"}))
      .sort((a,b)=>a.id.localeCompare(b.id)));
    assert.deepEqual(rows,full.all.map(e=>({id:e.id,title:e.title,role:e.role??e.kind,state:e.executionState,selected:e.id===studyMember})));
    await stationary(root,at);await shot(label+"-table");
    await button("Пространство").click();await space.locator("canvas").waitFor();
    const again=await visibleRoomKeys(members);assert.deepEqual(first.rooms,again.rooms);await stationary(root,at);
    report.levels.push({root,label,edges,rows,rooms:again.rooms,draws:again.drawn.draws});
  }
  try{
    const exact=await query(scope.rootId,at);
    assert.deepEqual(exact.all.map(compareFields),sort(expectedNodes).map(compareFields),"supplied authoritative organization differs");
    const whole=await query(null,at),member=whole.all.find(e=>e.id===studyMember);
    assert(member?.role==="worker"&&member.parentId,"expected a permanent worker in a module");
    let parent=whole.all.find(e=>e.id===member.parentId);const visited=new Set();
    while(parent?.parentId&&parent.kind!=="organization"&&parent.role!=="guardian"&&!visited.has(parent.id)){
      visited.add(parent.id);parent=whole.all.find(e=>e.id===parent.parentId);
    }
    assert(parent?.parentId,"no selected L2 module");
    for(const [root,label] of [[null,"L1"],[parent.id,"L2"],[studyMember,"L3"]])await verifyLevel(root,label);
    const root=scope.rootId;
    for(const speed of [1,4,10]){
      await page.goto(coordinate(root,at));await stationary(root,at);
      await button("История").click();await page.getByLabel("Скорость").selectOption(String(speed));
      await page.waitForFunction(()=>[...document.querySelectorAll("button")].some(b=>b.textContent==="Воспроизвести выборку"&&!b.disabled));
      const clock=await page.evaluate(()=>{
        const history=[],commit=document.querySelector('[data-testid="office-commit"]');
        const observer=new MutationObserver(()=>{const n=Number(commit.textContent);
          if(/^\d+$/.test(commit.textContent)&&history.at(-1)?.seq!==n)history.push({seq:n,ms:performance.now()});});
        observer.observe(commit,{childList:true,subtree:true,characterData:true});
        window.__officePlayback={history,observer};return performance.now();
      });
      await button("Воспроизвести выборку").click();
      await page.waitForFunction(()=>window.__officePlayback.history.length>=2,{},{timeout:15000});
      if(await button("Остановить воспроизведение").isVisible())await button("Остановить воспроизведение").click();
      const witnessed=await page.evaluate(()=>{const x=window.__officePlayback;x.observer.disconnect();return x.history.slice(0,2);});
      const facts=[];
      for(const w of witnessed){
        const r=await query(root,w.seq);facts.push({seq:w.seq,displayMs:w.ms-clock,entities:r.all.map(compareFields)});
      }
      report.speeds.push({speed,facts});await shot("speed-"+speed);
    }
    for(const sample of report.speeds.slice(1))assert.deepEqual(report.speeds[0].facts.map(r=>[r.seq,r.entities]),sample.facts.map(r=>[r.seq,r.entities]),"replay speed changed witness or canonical facts");
    report.completed=true;return report;
  }finally{
    await writeFile(join(outputDirectory,"office-historical-replay.json"),JSON.stringify(report,null,2)+"\n");
    await independent.close();
  }
}
