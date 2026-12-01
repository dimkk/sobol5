import { execFileSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const repo = resolve(process.argv[2] || ".");
const source = process.argv[3];
const git = (...args) => execFileSync("git", ["-C", repo, ...args], { encoding: "utf8" }).trim();
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const fromRepo = path => import(pathToFileURL(join(repo, path)));
const native = name => fromRepo("product/apps/server/src/sobol/" + name + ".ts");
const schema = "product/packages/contracts/src/sobol-office/v1/sobol-office-mcp-v1.schema.json";
const criteria = { kind:"draft", draft:{items:[{id:"fixture", description:"Check cursor controls",
  verification:{kind:"test",instruction:"Compare the issued pages."},required:true}]} };
const owner = {channel:"office",sessionId:"owner"};
const canonicalIds = rows => sha(JSON.stringify(rows));
class Check extends Error {}
function check(ok, label) { if (!ok) throw new Check(label); }

async function observe(report) {
  check(/^[0-9a-f]{40}$/.test(source || "") && git("rev-parse","HEAD") === source, "source-pin");
  report.source = source;
  report.productTree = git("rev-parse","HEAD:product");
  report.observerSha256 = sha(readFileSync(fileURLToPath(import.meta.url)));
  report.runtimeSha256 = sha(readFileSync(process.execPath));
  report.schemaSha256 = sha(readFileSync(join(repo,schema)));

  const { boundaryFixture } = await fromRepo("platform/greenfield/qualification/handoff2/independent/concurrent-office.mjs");
  const { runOrg, historicalOrgGraph, instanceId } = await native("orgTime");
  const { officeProgram } = await native("officeProgram");
  const { identify } = await native("officeAuthority");
  const { provisionProgram } = await native("officeProvision");
  const directory = mkdtempSync(join(tmpdir(),"sobol-cursor-controls-"));
  let db;
  try {
    const fixture = await boundaryFixture(join(directory,"office.sqlite"));
    db = fixture.db;
    const scope = fixture.scope;
    check(scope.rootId === null && scope.extent === "subtree", "fixture-root");
    function call(program) {
      db.exec("BEGIN");
      try { const result = runOrg(db,null,program); db.exec("COMMIT"); return result; }
      catch (error) { db.exec("ROLLBACK"); throw error; }
    }
    function page(operation, readPoint, token) {
      return call(officeProgram(owner,operation,{scope,readPoint,args:{},page:{limit:1,
        ...(token === undefined ? {} : {cursor:token})}}));
    }
    function available(result, label) {
      check(!result.error && result.page?.returned === 1 && result.readPoint, label);
      return result;
    }
    function expired(result, label) {
      check(result.error?.code === "CURSOR_EXPIRED" && !("data" in result) && !("page" in result), label);
      return result.error.code;
    }
    const op = "organization.get";
    const live = {mode:"live"};
    const fixed = seq => ({mode:"at",branchId:scope.branchId,commitSeq:seq});
    const first = available(page(op,live),"initial-page");
    const at = fixed(first.readPoint.commitSeq);
    const graph = call(historicalOrgGraph(scope.branchId,first.readPoint.branchRevision));
    const ordered = [...graph.nodes.keys()].sort().map(key => instanceId(graph.namespace,key));
    check(ordered.length > 2 && new Set(ordered).size === ordered.length, "ordered-source");
    const prior = available(page(op,at),"fixed-page");
    const token = prior.page.nextCursor;
    check(typeof token === "string" && token.length > 0, "fixed-handle");
    const actor = call(identify(owner));
    const before = fixture.expected();
    const write = call(officeProgram(owner,"workOrder.create",{scope,requestId:randomUUID(),expected:before,
      args:{title:"Second cursor control",description:"A real commit after pagination began.",
        criteria,assigneeId:null,priority:"normal",parentWorkOrderId:null}}));
    check(write.status === "succeeded" && write.commitSeq > at.commitSeq &&
      fixture.expected().policyRevision === before.policyRevision, "intervening-commit");
    let current = first;
    const ids = [];
    for (;;) {
      check(current.readPoint.branchId === scope.branchId && current.readPoint.commitSeq === at.commitSeq &&
        current.readPoint.branchRevision === first.readPoint.branchRevision && current.data.entities.length === 1, "page-cut");
      ids.push(current.data.entities[0].id);
      check(ids.length <= ordered.length, "page-count");
      if (!current.page.hasMore) { check(current.page.nextCursor === null, "last-page"); break; }
      check(typeof current.page.nextCursor === "string" && current.page.nextCursor.length > 0, "page-handle");
      current = available(page(op,live,current.page.nextCursor),"live-continuation");
    }
    check(canonicalIds(ids) === canonicalIds(ordered), "full-page-order");
    report.order = {pages:ids.length,keys:ordered.length,idsSha256:canonicalIds(ids),
      oracleSha256:canonicalIds(ordered),fixedSeq:at.commitSeq};
    const newer = fixed(write.commitSeq);
    const freshNewCut = available(page(op,newer),"newer-cut-positive");
    check(freshNewCut.readPoint.commitSeq === newer.commitSeq, "newer-cut-confirmed");
    const priorSecond = available(page(op,at,token),"original-cut-positive");
    check(priorSecond.data.entities[0].id === ordered[1], "original-second");
    report.cut = {from:at.commitSeq,to:newer.commitSeq,
      refusal:expired(page(op,newer,token),"changed-cut"),originalSecond:true,freshNewCut:true};
    const otherOp = "workOrders.list";
    const other = available(page(otherOp,at),"other-operation-positive");
    check(other.data.items.length === 1 && other.readPoint.commitSeq === at.commitSeq, "other-operation-result");
    report.operation = {original:op,other:otherOp,freshOther:true,
      refusal:expired(page(otherOp,at,token),"changed-operation")};
    const change = call(provisionProgram(owner.sessionId,{op:"control.grant",requestId:randomUUID(),scope,
      target:{sessionId:"observer"},permissions:["sobol:read"],expected:{policyRevision:before.policyRevision}}));
    check(change.policyRevision > before.policyRevision && fixture.expected().policyRevision === change.policyRevision,
      "policy-advanced");
    const after = call(identify(owner));
    check(actor.principal === after.principal && actor.epoch === after.epoch && actor.owner && after.owner, "same-principal");
    const later = available(page(op,at),"fresh-after-rotation");
    check(later.readPoint.commitSeq === at.commitSeq && later.data.entities[0].id === ordered[0] &&
      typeof later.page.nextCursor === "string" && later.page.nextCursor.length > 0, "fresh-first-after-rotation");
    const laterSecond = available(page(op,at,later.page.nextCursor),"fresh-continuation-after-rotation");
    check(laterSecond.data.entities[0].id === ordered[1] && laterSecond.readPoint.commitSeq === at.commitSeq,
      "fresh-second-after-rotation");
    report.policy = {before:before.policyRevision,after:change.policyRevision,samePrincipal:true,sameEpoch:true,
      freshContinuation:true,refusal:expired(page(op,at,token),"changed-policy")};
  } finally { db?.close(); rmSync(directory,{recursive:true,force:true}); }
}

const report = {format:"sobol.cursor-controls.v1",unobserved:["schema-version-change","sort-profile-change"]};
try { await observe(report); report.completed = true; }
catch (error) {
  report.completed = false;
  report.failedCheck = error instanceof Check ? error.message : "observer-execution";
  process.exitCode = 1;
}
console.log(JSON.stringify(report));
