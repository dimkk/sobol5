// Observe a new installation owner's actual browser cookie and visible pre-organization Office.
import {createRequire} from "node:module";
import {readFileSync} from "node:fs";
import {resolve} from "node:path";
import assert from "node:assert/strict";
const [dependencies,executablePath]=process.argv.slice(2);
const {origin,bootstrap}=JSON.parse(readFileSync(0,"utf8"));
assert.equal(new URL(origin).hostname,"127.0.0.1");
assert.equal(new URL(origin).protocol,"http:");
const {chromium}=createRequire(resolve(dependencies,"package.json"))("playwright");
const browser=await chromium.launch({executablePath,headless:true});
try{
  const context=await browser.newContext();
  const auth=await context.request.post(origin+"/api/auth/browser-session",{data:{credential:bootstrap},maxRedirects:0});
  assert.equal(auth.status(),200);assert.equal((await auth.json()).authenticated,true);
  const page=await context.newPage();await page.goto(origin+"/office");
  const heading=page.getByRole("heading",{name:"Создать организацию",exact:true});
  await heading.waitFor({state:"visible",timeout:20000});
  const state=await context.request.get(origin+"/api/auth/session",{maxRedirects:0});
  const grant=await state.json();assert.equal(state.status(),200);assert.equal(grant.authenticated,true);
  process.stdout.write(JSON.stringify({sessionMethod:grant.sessionMethod,scopes:grant.scopes,
    permissions:grant.permissions??[],sessionId:grant.sessionId,screen:await heading.innerText(),path:new URL(page.url()).pathname}));
}finally{await browser.close()}
