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
export async function captureHistoricalReplay({browser,context,origin,scope,studyMember,at,expectedNodes,outputDirectory,ownerRpc,onSelection=()=>{}}){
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
  const report={schema:"sobol.office-historical-replay.v1",scope,studyMember,at,levels:[],spatial:[],speeds:[],repetitions:[],shots:[]};
  let page,graph,table,space;
  const button=name=>page.getByRole("button",{name,exact:true});
  async function freshPage(){
    if(page)await page.close();
    page=await independent.newPage();
    graph=page.getByRole("list",{name:"Организационные связи"});
    table=page.getByRole("table").first();space=page.getByRole("region",{name:"Пространство Claw3D"});
  }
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
  async function playbackSample(root) {
    const sampleScope={...scope,rootId:root};
    const capabilities=await ownerRpc("sobol.officeQuery",{operation:"capabilities.get",input:{scope:sampleScope,readPoint:{mode:"live"},args:{}}});
    const canRead=capabilities.data?.availableOperations?.includes("events.read")===true;
    const sample=report.playbackSample={at,canRead,pages:[],positions:[]};
    assert(canRead,"historical observer lacks events.read at the selected scope");
    const afterCommitSeq=Math.max(0,at-200),seen=new Set();
    let cursor=null,through=afterCommitSeq;
    do {
      const page=await ownerRpc("sobol.officeQuery",{operation:"events.read",input:{scope:sampleScope,readPoint:cut,
        args:{afterCommitSeq},page:{limit:200,cursor}}});
      assert.equal(page.readPoint?.branchId,scope.branchId);
      assert.equal(page.readPoint.commitSeq,at);assert.equal(page.data.headCommitSeq,at);
      const delivered=page.data.deliveredThroughCommitSeq;
      assert(Number.isSafeInteger(delivered)&&delivered>=through&&delivered<=at);
      for(const event of page.data.events){
        assert(event.branchId===scope.branchId&&event.commitSeq>through&&event.commitSeq<=delivered);
        sample.positions.push(event.commitSeq);
      }
      sample.pages.push({count:page.data.events.length,deliveredThrough:delivered,hasMore:page.page.hasMore});
      if(!page.page.hasMore){assert.equal(delivered,at);break;}
      assert(delivered>through&&page.page.nextCursor&&!seen.has(page.page.nextCursor),"event cursor did not advance");
      through=delivered;cursor=page.page.nextCursor;seen.add(cursor);
    }while(true);
    sample.positions=[...new Set(sample.positions)].sort((a,b)=>a-b);
    assert(sample.positions.length>=2,"fewer than two authorized historical positions");
    return sample.positions;
  }
  async function playbackStatus(){
    return page.evaluate(()=>{
      const buttons=[...document.querySelectorAll("button")];
      const play=buttons.find(b=>b.textContent==="Воспроизвести выборку"||b.textContent==="Остановить воспроизведение");
      const select=[...document.querySelectorAll("label")].find(l=>l.textContent.includes("Скорость"))?.querySelector("select");
      const commit=document.querySelector('[data-testid="office-commit"]')?.textContent;
      const history=[...document.querySelectorAll("section > h2")].find(h=>h.textContent==="История и воспроизведение")?.parentElement;
      return {urlCut:new URL(location.href).searchParams.get("cut"),renderedCut:commit&&/^\d+$/.test(commit)?Number(commit):null,
        historyOpen:!!select,options:select?[...select.options].map(o=>Number(o.value)):[],speed:select?Number(select.value):null,
        playEnabled:!!play&&!play.disabled,playing:play?.textContent==="Остановить воспроизведение",
        eventCount:history?.querySelectorAll(":scope > ol li").length??0,
        alerts:[...document.querySelectorAll('[role="alert"]')].map(e=>/\b(?:FORBIDDEN|BINDING_STALE|HISTORY_UNAVAILABLE|HISTORY_TIME_UNAVAILABLE|NOT_FOUND|CURSOR_EXPIRED|RESNAPSHOT_REQUIRED|READ_POINT_MISMATCH|PAYLOAD_TOO_LARGE)\b/.exec(e.textContent)?.[0]??"unclassified"),
        rendered:window.__officePlayback?.history?.slice(0,8)??[]};
    });
  }
  function coordinate(root,seq,view="space"){
    const u=new URL("/office/"+encodeURIComponent(scope.organizationId),origin);u.searchParams.set("branch",scope.branchId);
    u.searchParams.set("cut",String(seq));u.searchParams.set("view",view);u.searchParams.set("selected",studyMember);
    if(root)u.searchParams.set("root",root);return u.href;
  }
  async function stationary(root,seq){
    const u=new URL(page.url());assert.equal(u.searchParams.get("branch"),scope.branchId);
    assert.equal(u.searchParams.get("root"),root);assert.equal(u.searchParams.get("selected"),studyMember);
    assert.equal(u.searchParams.get("cut"),String(seq));
    await page.waitForFunction(n=>document.querySelector('[data-testid="office-commit"]')?.textContent===String(n),seq);
    assert.equal(decodeURIComponent(u.pathname.split("/").at(-1)),scope.organizationId);
    return {organizationId:scope.organizationId,branchId:u.searchParams.get("branch"),root:u.searchParams.get("root"),
      selected:u.searchParams.get("selected"),commitSeq:Number(u.searchParams.get("cut")),view:u.searchParams.get("view")};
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
  async function graphEdges(roomPins,full){
    const displayed=await graph.locator("li").evaluateAll(items=>items.map(row=>({
      title:row.querySelector("button")?.textContent,
      labels:[...row.querySelectorAll(":scope > small")].map(label=>label.textContent),
    })));
    const byId=new Map(full.map(entity=>[entity.id,entity]));
    const edges=displayed.map(({title,labels})=>{
      // Room pins carry the public entity ID. Graph rows show names and parent arrows.
      const pins=roomPins.filter(pin=>pin.title===title);
      assert.equal(pins.length,1,"displayed graph title does not identify exactly one spatial room");
      const {id}=pins[0],entity=byId.get(id);
      assert.equal(labels.at(-1),`${entity.role??entity.kind} · ${entity.executionState}`);
      assert([1,2].includes(labels.length),"historical graph parent and metadata");
      let parentId=null;
      if(labels.length===2){
        assert(labels[0].endsWith(" → "),"missing displayed graph parent arrow");
        const parentText=labels[0].slice(0,-3),matches=full.filter(candidate=>candidate.title===parentText);
        assert(matches.length<=1,"ambiguous displayed parent in historical graph");
        parentId=matches.length?matches[0].id:parentText;
      }
      return {id,parentId,title};
    });
    return {edges:sort(edges),displayed};
  }
  async function verifyLevel(root,label,repetition){
    const prefix=repetition===1?"":"r2-";
    const full=await query(root,at),members=visible(full.all,root,full.advisor);
    report.activeCheck=label+".open";
    await page.goto(coordinate(root,at));await page.getByRole("heading",{name:new RegExp("^"+label+" ·")}).waitFor();
    await stationary(root,at);await space.locator("canvas").waitFor();
    report.activeCheck=label+".spatial";
    const first=await visibleRoomKeys(members);await shot(prefix+label+"-3d");
    const selected={label,root,repetition,...first,shot:report.shots.at(-1),coordinate:await stationary(root,at)};
    report.spatial.push(selected);
    if(label==="L1"&&repetition===1)await onSelection(selected);
    report.activeCheck=label+".graph";
    await button("Граф").click();await graph.waitFor();
    const {edges,displayed}=await graphEdges(first.rooms,full.all);
    assert.deepEqual(edges,sort(members).map(e=>({id:e.id,parentId:e.parentId,title:e.title})));
    await stationary(root,at);await shot(prefix+label+"-graph");
    report.activeCheck=label+".table";
    await button("Таблица").click();await table.waitFor();
    while(await button("Показать ещё").isVisible()){
      const initial=await table.locator("tbody tr").count();await button("Показать ещё").click();
      await page.waitForFunction(n=>document.querySelectorAll("main table tbody tr").length>n,initial);
    }
    const rows=await table.locator("tbody tr").evaluateAll(tr=>tr.map(row=>({id:row.querySelector("td small")?.textContent,
      title:row.querySelector("td button")?.textContent,role:row.cells[1].textContent,state:row.cells[2].textContent,selected:row.getAttribute("aria-selected")==="true"}))
      .sort((a,b)=>a.id.localeCompare(b.id)));
    assert.deepEqual(rows,full.all.map(e=>({id:e.id,title:e.title,role:e.role??e.kind,state:e.executionState,selected:e.id===studyMember})));
    await stationary(root,at);await shot(prefix+label+"-table");
    report.activeCheck=label+".spatial-return";
    await button("Пространство").click();await space.locator("canvas").waitFor();
    const again=await visibleRoomKeys(members);assert.deepEqual(first.rooms,again.rooms);await stationary(root,at);
    return {root,label,edges,displayedGraph:displayed,rows,rooms:again.rooms,draws:again.drawn.draws};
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
    for(const repetition of [1,2]){
      await freshPage();
      const pass={repetition,at,studyMember,levels:[]};report.repetitions.push(pass);
      for(const [root,label] of [[null,"L1"],[parent.id,"L2"],[studyMember,"L3"]]){
        const level=await verifyLevel(root,label,repetition);pass.levels.push(level);
        if(repetition===1)report.levels.push(level);
      }
    }
    const projection=pass=>pass.levels.map(({root,label,edges,displayedGraph,rows,rooms})=>({root,label,edges,displayedGraph,rows,rooms}));
    assert.deepEqual(projection(report.repetitions[0]),projection(report.repetitions[1]),"repeated historical replay changed its visible projection");
    const root=scope.rootId;
    report.activeCheck="playback.sample";
    const points=await playbackSample(root);
    report.playbackAttempts=[];
    for(const speed of [1,4,10]){
      const attempt={speed};report.playbackAttempts.push(attempt);
      const phase=name=>{report.activeCheck=`playback.${speed}.${name}`;};
      phase("open");await freshPage();
      await page.goto(coordinate(root,at,"table"));await stationary(root,at);
      phase("history");await button("История").click();
      const selector=page.getByLabel("Скорость");await selector.waitFor();
      attempt.options=await selector.locator("option").evaluateAll(options=>options.map(o=>Number(o.value)));
      assert(attempt.options.includes(speed),"required playback speed is absent");
      await selector.selectOption(String(speed));
      phase("event-list");
      const section=page.locator("section").filter({has:page.getByRole("heading",{name:"История и воспроизведение",exact:true})});
      const shown=section.locator(":scope > ol").getByRole("button");
      await shown.first().waitFor();
      const listed=await shown.evaluateAll(items=>[...new Set(items.map(item=>Number(item.textContent)))].sort((a,b)=>a-b));
      assert.deepEqual(listed,points,"rendered event positions differ from the authorized fixed window");
      phase("start");
      await page.waitForFunction(()=>[...document.querySelectorAll("button")].some(b=>b.textContent==="Воспроизвести выборку"&&!b.disabled));
      const clock=await page.evaluate(()=>{
        const history=[],commit=document.querySelector('[data-testid="office-commit"]');
        const observer=new MutationObserver(()=>{const n=Number(commit.textContent);
          if(/^\d+$/.test(commit.textContent)&&history.at(-1)?.seq!==n)history.push({seq:n,ms:performance.now()});});
        observer.observe(commit,{childList:true,subtree:true,characterData:true});
        window.__officePlayback={history,observer};return performance.now();
      });
      await button("Воспроизвести выборку").click();
      phase("first-render");await page.waitForFunction(()=>window.__officePlayback.history.length>=1,null,{timeout:15000});
      phase("second-render");await page.waitForFunction(()=>window.__officePlayback.history.length>=2,null,{timeout:15000});
      phase("stop");
      if(await button("Остановить воспроизведение").isVisible())await button("Остановить воспроизведение").click();
      const witnessed=await page.evaluate(()=>{const x=window.__officePlayback;x.observer.disconnect();return x.history.slice(0,2);});
      assert.deepEqual(witnessed.map(w=>w.seq),points.slice(0,2),"playback skipped or substituted an authorized cut");
      phase("canonical-facts");
      const facts=[];
      for(const w of witnessed){
        const r=await query(root,w.seq);facts.push({seq:w.seq,displayMs:w.ms-clock,entities:r.all.map(compareFields)});
      }
      report.speeds.push({speed,facts});phase("screenshot");await shot("speed-"+speed);
    }
    for(const sample of report.speeds.slice(1))assert.deepEqual(report.speeds[0].facts.map(r=>[r.seq,r.entities]),sample.facts.map(r=>[r.seq,r.entities]),"replay speed changed witness or canonical facts");
    delete report.activeCheck;report.completed=true;return report;
  }catch(error){
    if(report.activeCheck?.startsWith("playback.")&&page){
      report.playbackFailure={phase:report.activeCheck,errorType:error.name,
        browser:await playbackStatus().catch(()=>null)};
    }
    throw error;
  }finally{
    await writeFile(join(outputDirectory,"office-historical-replay.json"),JSON.stringify(report,null,2)+"\n");
    await independent.close();
  }
}
