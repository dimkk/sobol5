import {createRequire} from "node:module";
import {readFileSync} from "node:fs";
import {resolve} from "node:path";
import {isDeepStrictEqual} from "node:util";
import assert from "node:assert/strict";
const [dependencies,executablePath]=process.argv.slice(2);
const {origin,bootstrap,scope,cut}=JSON.parse(readFileSync(0,"utf8"));
assert.equal(new URL(origin).hostname,"127.0.0.1");
const {chromium}=createRequire(resolve(dependencies,"package.json"))("playwright");
const browser=await chromium.launch({executablePath,headless:true});
try {
  const context=await browser.newContext(),page=await context.newPage();
  const login=await context.request.post(origin+"/api/auth/browser-session",{data:{credential:bootstrap},maxRedirects:0});
  assert.equal(login.status(),200);
  const pages=new Map();
  let capabilities;
  function frames(e){try {const x=JSON.parse(String(e.payload));return Array.isArray(x)?x:[x]} catch{return []}}
  page.on("websocket",ws=>{
    const sent=new Map();
    ws.on("framesent",e=>{for(const msg of frames(e)){
      const p=msg.payload;
      if(msg._tag==="Request" && msg.tag==="sobol.officeQuery" && p?.operation==="capabilities.get" &&
         isDeepStrictEqual(p.input.scope,scope) && p.input.readPoint?.mode==="live")
        sent.set(msg.id,{grant:p.input});
      if(msg._tag==="Request" && msg.tag==="sobol.officeQuery" && p?.operation==="organization.get" &&
         isDeepStrictEqual(p.input.scope,scope) && isDeepStrictEqual(p.input.readPoint,cut) && p.input.args.includeInactive===true)
        sent.set(msg.id,p.input);
    }});
    ws.on("framereceived",e=>{for(const msg of frames(e)){
      if(msg._tag==="Exit" && sent.has(msg.requestId) && msg.exit?._tag==="Success"){
        const q=sent.get(msg.requestId);
        if(q.grant)capabilities={request:q.grant,response:msg.exit.value};
        else pages.set(q.page?.cursor??"",{request:q,response:msg.exit.value});
        sent.delete(msg.requestId);
      }
    }});
  });
  const url=new URL("/office/"+encodeURIComponent(scope.organizationId),origin);
  url.searchParams.set("branch",scope.branchId);url.searchParams.set("cut",String(cut.commitSeq));url.searchParams.set("view","table");
  await page.goto(url.href);
  const table=page.getByRole("table").first();
  await table.waitFor({state:"visible",timeout:18000});
  const deadline=Date.now()+23000;
  let ordered;
  while(Date.now()<deadline){
    let key="";const found=[],seen=new Set();
    while(pages.has(key) && !seen.has(key)){
      seen.add(key);const item=pages.get(key);found.push(item);
      if(!item.response.page.hasMore){ordered=found;break}
      key=item.response.page.nextCursor;
    }
    if(ordered && capabilities)break;
    const more=page.getByRole("button",{name:"Показать ещё",exact:true});
    if(await more.isVisible())await more.click();
    else await page.waitForTimeout(100);
  }
  assert(capabilities?.response.data.availableOperations.length,"missing real Office capability grant");
  assert(ordered?.length,"physical Office did not exhaust the fixed historical cursor");
  assert(await table.locator("tr").count()>1,"Office rendered no data rows");
  process.stdout.write(JSON.stringify({pages:ordered,capabilities,visibleRows:await table.locator("tr").count(),path:new URL(page.url()).pathname}));
} finally {await browser.close()}
