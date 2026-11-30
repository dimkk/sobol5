import assert from "node:assert/strict";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- The standalone node:test fixture uses real filesystem and Git objects without a T3 runtime.
import { execFileSync } from "node:child_process";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- The standalone node:test fixture uses real filesystem and Git objects without a T3 runtime.
import { createHash, randomUUID } from "node:crypto";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- The standalone node:test fixture uses real filesystem and Git objects without a T3 runtime.
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- The standalone node:test fixture uses real filesystem and Git objects without a T3 runtime.
import { join } from "node:path";
import { test } from "node:test";
import { prepareOfficeWorktree, sealOfficeWorktree, storeOfficeInputs, prepareReviewerTree } from "./officeWorktree.ts";

test("sealed native workspace forks share immutable objects and have separate writable checkouts",async()=>{
  const base=mkdtempSync(join(tmpdir(),"native-work-orders-")),store=join(base,"artifacts.git");
  try{
    mkdirSync(store,{mode:0o700});execFileSync("git",["init","--bare","--quiet",store]);
    const git=(args:string[],input?:string)=>execFileSync("git",["-C",store,...args],{input,encoding:"utf8"}).trimEnd();
    const blob=git(["hash-object","-w","--stdin"],"original\n");
    const tree=git(["mktree"],"100644 blob "+blob+"\tresult.txt\n");
    const fromImport=await storeOfficeInputs([{path:"result.txt",executable:false,bytes:Buffer.from("original\n")}],store);
    assert.equal(fromImport.tree,tree);
    const id=randomUUID(),one=await prepareOfficeWorktree(id,tree,store),two=await prepareOfficeWorktree(randomUUID(),tree,store);
    assert.equal(readFileSync(join(one,"result.txt"),"utf8"),"original\n");
    writeFileSync(join(one,"result.txt"),"only the first branch\n");
    assert.equal(readFileSync(join(two,"result.txt"),"utf8"),"original\n");
    assert.equal(await prepareOfficeWorktree(id,tree,store),one);
    await assert.rejects(prepareOfficeWorktree(id,null,store),/provenance changed/);
    await assert.rejects(prepareOfficeWorktree(randomUUID(),blob,store),/sealed tree/);
    const link=git(["hash-object","-w","--stdin"],"../../private-file");
    const escaped=git(["mktree"],"120000 blob "+link+"\toutside\n");
    await assert.rejects(prepareOfficeWorktree(randomUUID(),escaped,store),/link leaves/);
    const empty=await prepareOfficeWorktree(randomUUID(),null,store);
    assert.equal(execFileSync("git",["-C",empty,"ls-files"],{encoding:"utf8"}),"");
    mkdirSync(join(one,"results"));writeFileSync(join(one,"results","answer.txt"),"verified receiver bytes\n");
    const sealed=await sealOfficeWorktree(id,tree,store);
    assert.notEqual(sealed.tree,tree);assert.equal(sealed.results.length,1);
    assert.equal(sealed.results[0]!.name,"results/answer.txt");
    assert.equal(git(["cat-file","blob",sealed.results[0]!.oid]),"verified receiver bytes");
    assert.equal(git(["rev-parse","refs/sobol/assets/"+sealed.tree]),sealed.tree);
    const fork=await prepareOfficeWorktree(randomUUID(),sealed.tree,store);
    assert.equal(readFileSync(join(fork,"results","answer.txt"),"utf8"),"verified receiver bytes\n");
    const digest=(value:string)=>"sha256:"+createHash("sha256").update(value).digest("hex");
    const context={producerWorkOrderId:"work",input:{path:"app.mjs",oid:blob,digest:digest("original\n")},
      artifact:{name:"results/answer.txt",id:"result",oid:sealed.results[0]!.oid,digest:digest("verified receiver bytes\n")},
      criteria:{id:"criteria",revision:1,digest:digest("{}"),body:"{}"},plan:{revision:1,steps:[],digest:digest("[]")}};
    const reviewer=await prepareOfficeWorktree(randomUUID(),await prepareReviewerTree(context,null,store),store);
    assert.equal(readFileSync(join(reviewer,"review/input/app.mjs"),"utf8"),"original\n");
    assert.equal(readFileSync(join(reviewer,"review/artifact/results/answer.txt"),"utf8"),"verified receiver bytes\n");
    await assert.rejects(prepareReviewerTree({...context,input:{...context.input,digest:digest("wrong")}},null,store),/bytes changed/);
    chmodSync(store,0o755);
    await assert.rejects(prepareOfficeWorktree(randomUUID(),null,store),/Untrusted/);
  }finally{rmSync(base,{recursive:true,force:true});}
});
