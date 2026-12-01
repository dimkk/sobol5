import assert from "node:assert/strict";
import {createHash,randomUUID} from "node:crypto";
import {mkdir,writeFile} from "node:fs/promises";
import {join} from "node:path";
import {spawnSync} from "node:child_process";
import {fileURLToPath} from "node:url";
import {seedOffice} from "../office_browser_profile.mjs";

const sha=b=>createHash("sha256").update(b).digest("hex");
const ordered=rows=>rows.sort((a,b)=>a.id.localeCompare(b.id));
const reportCodes=new Set(["AssertionError","TimeoutError","Error"]);
export async function observeOffice({browser,context,page,origin,bootstrap,outputDirectory,ownerRpc}){
  await mkdir(outputDirectory,{recursive:true});
  const evidence={schema:"sobol.h2-office-ui-primary.v1",browser:browser.version(),origin,seed:4387,
    cases:{},http:[],console:[],websockets:[],shots:[],mutations:[],crashes:[],moveWire:[]};
  const button=name=>page.getByRole("button",{name,exact:true});
  let activeCase=null;
  function watch(current){
  current.setDefaultTimeout(12000);
  current.on("crash",()=>evidence.crashes.push({case:activeCase}));
  current.on("response",r=>{
    const u=new URL(r.url());
    if(["http:","https:"].includes(u.protocol))evidence.http.push({origin:u.origin,path:u.pathname,status:r.status(),method:r.request().method(),type:r.request().resourceType()});
  });
  current.on("console",m=>evidence.console.push({type:m.type(),sha256:sha(m.text())}));
  current.on("pageerror",e=>evidence.console.push({type:"pageerror",sha256:sha(e.message)}));
  current.on("websocket",ws=>{const u=new URL(ws.url());evidence.websockets.push({host:u.host,path:u.pathname});});
  }
  watch(page);
  // This named evaluation is retained as a native Chromium result in the raw trace.
  // It reads the document independently of the driver's per-view summaries.
  function sobolOfficeDomWitnessV1(){
    const inspector=document.querySelector('aside[aria-label="Инспектор"]');
    const fields=Object.fromEntries([...inspector?.querySelectorAll("dt")??[]].map(el=>[el.textContent,el.nextElementSibling?.textContent]));
    const space=document.querySelector('[aria-label="Пространство Claw3D"]');
    const graph=document.querySelector('[aria-label="Организационные связи"]');
    const table=document.querySelector("main table")??document.querySelector("table");
    return JSON.stringify({href:location.href,cut:document.querySelector('[data-testid="office-commit"]')?.textContent,
      inspector:inspector?{id:fields["Идентификатор"],state:fields["Состояние"],title:inspector.querySelector("h2")?.textContent}:null,
      heading:[...document.querySelectorAll("h1,h2")].map(n=>n.textContent),
      controls:[...document.querySelectorAll("button")].map(n=>n.textContent).filter(t=>t==="Проверить команду"),
      roomLayout:space?.querySelector("canvas") ? {
        width:space.querySelector("canvas").clientWidth,height:space.querySelector("canvas").clientHeight,
        markers:[...space.querySelectorAll("button.so-pin")].map(n=>({id:n.title,x:parseFloat(n.style.left),y:parseFloat(n.style.top)}))
      } : null,
      pins:space?.querySelector("canvas")?[...space.querySelectorAll("button.so-pin")].map(n=>({id:n.title,title:n.textContent})):null,
      graph:graph?[...graph.querySelectorAll("li")].map(n=>({title:n.querySelector("button")?.textContent,badge:[...n.querySelectorAll("small")].at(-1)?.textContent})):null,
      table:table?[...table.querySelectorAll("tbody tr")].map(n=>({id:n.querySelector("td small")?.textContent,title:n.querySelector("td button")?.textContent,state:n.cells[2]?.textContent})):null});
  }
  function captureMoveWire(setup){
    setup.on("websocket",socket=>{
      if(new URL(socket.url()).pathname!=="/ws")return;
      const sent=new Map();
      function packets(data){try{const value=JSON.parse(data.toString());return Array.isArray(value)?value:[value];}catch{return [];}}
      socket.on("framesent",({payload})=>{
        for(const p of packets(payload))if(p._tag==="Request"&&p.tag==="sobol.officeCommand"&&p.payload?.operation==="structure.change"&&p.payload?.input?.args?.action==="move"){
          sent.set(String(p.id),{tag:p.tag,operation:p.payload.operation,input:p.payload.input});
        }
      });
      socket.on("framereceived",({payload})=>{
        for(const p of packets(payload))if(p._tag==="Exit"&&sent.has(String(p.requestId))){
          const request=sent.get(String(p.requestId));sent.delete(String(p.requestId));
          evidence.moveWire.push({path:"/ws",request,exit:p.exit});
        }
      });
    });
  }
  async function shot(id){
    const name=id+".png";
    await context.tracing.group("sobol-office-stage/"+id);
    try{
      await page.evaluate(sobolOfficeDomWitnessV1);
      const data=await page.screenshot({path:join(outputDirectory,name),animations:"disabled"});
      const digest=sha(data);
      await context.tracing.group("sobol-office-png/"+digest);
      await context.tracing.groupEnd();
      evidence.shots.push({name,sha256:digest});
    }finally{await context.tracing.groupEnd();}
  }
  async function check(id,fn){
    const details={};let stage="begin";activeCase=id;
    try{await fn(details,s=>stage=s);evidence.cases[id]={status:"PASS",details};}
    catch(e){
      const msg=String(e.message).split("\n")[0];
      console.error("case diagnostic",id,stage,msg.replace(/[a-f0-9]{64,}/g,"[digest]").slice(0,200));
      evidence.cases[id]={status:"FAIL",stage,errorType:reportCodes.has(e.name)?e.name:"Error",details};}
  }
  const urlPoint=()=>{
    const u=new URL(page.url());
    return {origin:u.origin,path:u.pathname,branch:u.searchParams.get("branch"),cut:u.searchParams.get("cut"),root:u.searchParams.get("root"),selected:u.searchParams.get("selected")};
  };
  const navigate=async(root,cut,view,selected)=>{
    const u=new URL("/office/"+fixture.scope.organizationId,origin);
    for(const [key,val] of Object.entries({branch:fixture.scope.branchId,root,cut:String(cut),view,selected}))if(val)u.searchParams.set(key,val);
    await page.goto(u.href);
    await page.waitForFunction(n=>document.querySelector('[data-testid="office-commit"]')?.textContent===n,String(cut));
  };
  async function inspect(id){
    const section=page.getByRole("complementary",{name:"Инспектор",exact:true});

    await page.waitForFunction(id=>[...document.querySelectorAll('aside[aria-label="Инспектор"] dt')].some(dt=>dt.textContent==="Идентификатор" && dt.nextElementSibling?.textContent===id),id);
    const fields=await section.locator("dt").evaluateAll(nodes=>Object.fromEntries(nodes.map(n=>[n.textContent,n.nextElementSibling?.textContent])));
    assert.equal(fields["Идентификатор"],id);assert(fields["Состояние"]);
    return {id:fields["Идентификатор"],state:fields["Состояние"],title:await section.locator("h2").innerText()};
  }
  async function view(name,selected){
    let nodes=[];
    if(name==="space"){
      const space=page.getByRole("region",{name:"Пространство Claw3D"});await space.locator("canvas").waitFor({state:"visible"});
      const pins=space.locator("button.so-pin");
      for(let i=0;i<14&&await pins.count()<2;i++)await button("Приблизить").click();
      const actual=await pins.evaluateAll(p=>p.map(n=>({id:n.title,title:n.textContent,selected:n.getAttribute("aria-pressed")==="true"})));
      for(const a of actual){await space.getByRole("button",{name:a.title,exact:true}).click();nodes.push({...await inspect(a.id)});}
      return {nodes:ordered(nodes),priorSelected:actual.filter(a=>a.selected).map(a=>a.id)};
    }
    if(name==="graph"){
      const graph=page.getByRole("list",{name:"Организационные связи"});await graph.waitFor();
      for(const row of await graph.locator("li").all()){
        const choose=row.getByRole("button");const title=await choose.innerText();const badge=await row.locator("small").last().innerText();
        await choose.click();const id=urlPoint().selected;assert(id);
        const data=await inspect(id);assert.equal(data.title,title);assert(badge.endsWith("· "+data.state));nodes.push(data);
      }
    }else{
      const table=page.getByRole("table").first();await table.waitFor();
      while(await button("Показать ещё").isVisible())await button("Показать ещё").click();
      nodes=await table.locator("tbody tr").evaluateAll(rows=>rows.map(row=>({id:row.querySelector("td small")?.textContent,
        title:row.querySelector("td button")?.textContent,state:row.cells[2]?.textContent})));
    }
    return {nodes:ordered(nodes)};
  }
  const trace=join(outputDirectory,"browser.private.zip");
  let fixture;
  try{
    await context.tracing.start({screenshots:true,snapshots:false,sources:false});
    await check("OF-01",async(d,stage)=>{
      stage("navigate");const response=await page.goto(origin+"/office");assert(response);
      await page.getByRole("heading",{name:"Соболь Office",exact:true}).waitFor();
      await page.getByLabel("Название",{exact:true}).waitFor();
      d.document={origin:new URL(response.url()).origin,path:new URL(response.url()).pathname,status:response.status(),title:await page.title()};
      d.heading=await page.getByRole("heading",{name:"Соболь Office",exact:true}).innerText();
      d.creationControl=await button("Проверить команду").isVisible();
      assert.equal(d.document.status,200);assert.equal(d.creationControl,true);await shot("OF-01-launch");
    });
    // Fixture provisioning uses its own stable page. A failed Office renderer
    // must leave later, independently observed browser cases runnable.
    const setupPage=await context.newPage();
    captureMoveWire(setupPage);
    await setupPage.goto(origin+"/api/auth/session");
    const raw=async(tag,payload)=>{
      const reply=await ownerRpc(setupPage,tag,payload);
      if(tag==="sobol.officeCommand")evidence.mutations.push({op:payload.operation,input:payload.input,response:reply});
      return reply;
    };
    fixture=await seedOffice(raw,null,24);
    evidence.fixture={scope:fixture.scope,nested:fixture.nested,module:fixture.module,member:fixture.deep,cut:fixture.lastCommitSeq};
    const setSelected=async id=>{
      const title=await page.getByRole("complementary",{name:"Инспектор"}).locator("h2").count();
      const u=new URL(page.url());
      if(u.searchParams.get("selected")!==id || !title){
        const target=page.getByRole("button",{name:"Архивист 4387",exact:true}).first();
        await target.click();
      }
      assert.equal(urlPoint().selected,id);return inspect(id);
    };
    await check("OF-04",async(d,stage)=>{
      stage("spatial");const id=fixture.deep; d.modes=[];
      await navigate(fixture.nested,fixture.lastCommitSeq,"space",id);
      for(const [mode,label] of [["space",null],["graph","Граф"],["table","Таблица"],["space","Пространство"]]){
        stage(mode);if(label)await button(label).click();
        d.lastEntrance={mode,point:urlPoint(),headings:await page.getByRole("heading").allTextContents(),
          pinCount:await page.locator(".so-pin").count(),asideCount:await page.getByRole("complementary",{name:"Инспектор"}).count()};
        // The mode transition itself must retain the selection before any probe click.
        assert.equal(urlPoint().selected,id);
        const entrance={point:urlPoint(),inspector:await inspect(id)};
        const observation=await view(mode,id);await setSelected(id);
        const image="OF-04-"+d.modes.length+"-"+mode;
        await shot(image);d.modes.push({mode,entrance,...observation,exit:urlPoint(),image:image+".png"});
      }
      assert(d.modes[0].nodes.length>=2);
      for(const m of d.modes){assert.deepEqual(m.nodes,d.modes[0].nodes);assert.deepEqual(m.entrance,d.modes[0].entrance);assert.deepEqual(m.exit,d.modes[0].entrance.point);}
    });
    await page.close().catch(()=>{});
    page=await context.newPage();watch(page);
    await check("OF-05",async(d,stage)=>{
      const cut=fixture.lastCommitSeq;
      stage("read room identities");
      await navigate(null,cut,"space",null);
      const canvas=page.getByLabel("Рабочие места матрёшек",{exact:true});
      const pins=page.locator(".so-scene .so-pin");
      await canvas.waitFor({state:"visible"});
      for(let i=0;i<10 && await pins.count()<20;i++) await button("Приблизить").click();
      const roster=await pins.evaluateAll(nodes=>nodes.map(node=>node.title));
      assert(roster.length>=20);assert.deepEqual(roster,[...roster].sort());
      await shot("OF-05-roster");
      const targets=new Map();
      for(const ordinal of [10,20]){
        stage("locate room "+ordinal);
        const id=roster[ordinal-1];
        await navigate(null,cut,"space",id);
        await button("Вписать").click();
        await button("Отдалить").click();
        await inspect(id);
        await page.waitForFunction(()=>document.querySelectorAll(".so-scene .so-pin").length===1);
        const pin=pins.first();assert.equal(await pin.getAttribute("title"),id);
        const point=await pin.evaluate(node=>({x:parseFloat(node.style.left),y:parseFloat(node.style.top)}));
        targets.set(ordinal,{id,point});
        await shot("OF-05-anchor-"+ordinal);
      }
      d.picks=[];
      for(const [ordinal,label] of [[10,"ten"],[20,"twenty"],[10,"ten-again"]]){
        stage("pick "+label);
        const {id,point}=targets.get(ordinal);
        assert.notEqual(urlPoint().selected,id);
        await canvas.scrollIntoViewIfNeeded();
        const under=await canvas.evaluate((el,p)=>{const box=el.getBoundingClientRect();return document.elementFromPoint(box.left+p.x,box.top+p.y)===el;},point);
        assert.equal(under,true);
        await context.tracing.group("sobol-room-pick/"+label);
        try{
          await canvas.click({position:point});
          const inspector=await inspect(id);
          assert.equal(urlPoint().selected,id);
          await shot("OF-05-"+label);
          d.picks.push({ordinal,point,inspector,location:urlPoint()});
        }finally{await context.tracing.groupEnd();}
      }
    });
    await page.close().catch(()=>{});
    page=await context.newPage();watch(page);
    const change={scope:fixture.scope,requestId:randomUUID(),expected:fixture.last,
      args:{action:"move",entityId:fixture.deep,newParentId:fixture.module}};
    const moved=await raw("sobol.officeCommand",{operation:"structure.change",input:change});
    const durable=moved?._tag==="Success"?moved.value:moved;
    await check("OF-11",async(d,stage)=>{
      assert.equal(durable.status,"succeeded");d.move=durable;d.frames=[];
      for(const [cut,label,root] of [[fixture.lastCommitSeq,"before",fixture.nested],[durable.commitSeq,"after",fixture.nested],[fixture.lastCommitSeq,"before-again",fixture.nested],[durable.commitSeq,"new-parent",fixture.module]]){
        stage(label);await navigate(root,cut,"table",null);
        const records=await view("table");assert(records.nodes.length>0);
        const image="OF-11-"+label;await shot(image);
        d.frames.push({point:urlPoint(),nodes:records.nodes,image:image+".png"});
      }
      assert(d.frames[0].nodes.some(n=>n.id===fixture.deep));assert(!d.frames[1].nodes.some(n=>n.id===fixture.deep));
      assert.deepEqual(d.frames[0].nodes,d.frames[2].nodes);assert(d.frames[3].nodes.some(n=>n.id===fixture.deep));
    });
  } catch(error) {
    evidence.setupErrorType=reportCodes.has(error.name)?error.name:"Error";
    for(const id of ["OF-01","OF-04","OF-05","OF-11"])
      if(!evidence.cases[id])evidence.cases[id]={status:"NOT_RUN",stage:"fixture-or-browser-unavailable",details:{}};
  } finally {
    await context.tracing.stop({path:trace});
    const cookies=await context.cookies();
    const sanitizer=spawnSync("/usr/bin/python3",["-I",fileURLToPath(new URL("./office_trace.py",import.meta.url)),trace],
      {input:JSON.stringify([bootstrap,...cookies.map(c=>c.value)]),stdio:["pipe","pipe","pipe"]});
    if(sanitizer.status!==0){
      await writeFile(join(outputDirectory,"office.partial.json"),JSON.stringify(evidence)+"\n");
      const error=sanitizer.stderr.toString().split("\n").filter(v=>/^(TypeError|ValueError|JSONDecodeError|AttributeError|PermissionError|FileNotFoundError):/.test(v)).at(-1)||"sanitizer exit "+sanitizer.status;
      throw Error("Raw browser trace "+error);
    }
    evidence.trace=JSON.parse(sanitizer.stdout.toString());
    await writeFile(join(outputDirectory,"office.json"),JSON.stringify(evidence)+"\n",{mode:0o600});
  }
}
