import assert from "node:assert/strict";
import {DatabaseSync} from "node:sqlite";
import {test} from "node:test";
import {orgSchema} from "./orgSchema.ts";
import {historicalOrgGraph,instanceId,orgTransaction,publishOfficeArtifact,recordOrgDecisionProgram,runOrg} from "./orgTime.ts";

test("selective publication preserves the source and copies only signed artifact bytes into the chosen parent",()=>{
  const db=new DatabaseSync(":memory:");
  try {
    for(const ddl of orgSchema)db.exec(ddl);
    for(const branch of ["source","target"])orgTransaction(db,{op:"init",branch});
    const put=(branch:string,expected:number,key:string,kind:string,parent:string|null,refs:{kind:string;oid:string}[]=[]) =>
      orgTransaction(db,{op:"put",branch,expected,request:branch+"."+key,entity:{key,kind,parent,refs}});
    put("source",0,"order","order",null);
    put("source",1,"file","artifact","order",[{kind:"artifact",oid:"a".repeat(40)}]);
    put("source",2,"criteria","criteria","order",[{kind:"criteria",oid:"b".repeat(40)}]);
    put("source",3,"money","budget","order");
    put("target",0,"parent","order",null);
    const approval={op:"accept",branch:"source",request:"review",expected:4,key:"owner",result:"file",
      criteria:"criteria",evidence:{kind:"evidence",oid:"c".repeat(40)}};
    orgTransaction(db,approval);
    const meta={artifactDigest:"sha256:"+"a".repeat(64),acceptanceDigest:"sha256:"+"c".repeat(64),
      criteriaDigest:"sha256:"+"b".repeat(64),criteriaRevision:1,sourceCommitSeq:20};
    const graph=(b:string)=>runOrg(db,null,historicalOrgGraph(b));
    const publish=(decision:string)=>runOrg(db,null,publishOfficeArtifact(graph("target"),graph("source"),"file",decision,"parent",meta));
    assert.throws(()=>publish("owner"),/independent verified result required/);
    // Native seam following independent signature verification. The public adapter
    // must also match its Handoff review assignment, run identity and content digest.
    runOrg(db,null,recordOrgDecisionProgram({...approval,expected:5,key:"verified",request:"independent"},"d".repeat(64)));
    const before=graph("source");
    const receipt=publish("verified"),target=graph("target"),leaf=target.nodes.get(receipt.key)!;
    assert.equal(target.at,2);
    assert.equal(leaf.parent,"parent");
    assert.equal(leaf.kind,"artifact");
    assert.deepEqual(leaf.refs,[{kind:"artifact",oid:"a".repeat(40)}]);
    assert.equal(JSON.parse(leaf.text!).sourceOrigin,before.nodes.get("file")!.origin);
    assert.equal(JSON.parse(leaf.text!).sourceProducerWorkOrderId,instanceId(before.namespace,"order"));
    assert.ok(leaf.links.every(link=>link.external===before.namespace));
    assert.equal(target.nodes.size,2);
    assert.throws(()=>orgTransaction(db,{op:"put",branch:"target",request:"replace.publication",expected:2,
      entity:{...leaf,state:"draft",refs:[]}}),/immutable verified publication/);
    assert.throws(()=>orgTransaction(db,{op:"put",branch:"target",request:"forge.publication",expected:2,
      entity:{kind:"artifact",key:"p."+"9".repeat(38),state:"published",refs:[]}}),/immutable verified publication/);
    assert.equal(graph("source").at,before.at);
    assert.equal(publish("verified").at,2);
    assert.throws(()=>runOrg(db,null,publishOfficeArtifact(target,before,"file","verified","parent",
      {...meta,criteriaRevision:219})),/target result conflict/);
  } finally {db.close();}
});
