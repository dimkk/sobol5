import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve, join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { pathToFileURL } from "node:url";

const [root, receipts, selectSeed, selectSequence] = process.argv.slice(2);
const source = resolve(root);
const modulePath = p => pathToFileURL(join(source,"product/apps/server/src/sobol",p));
const {orgSchema} = await import(modulePath("orgSchema.ts"));
const {orgTransaction} = await import(modulePath("orgTime.ts"));
const specPath = join(source,"platform/greenfield/qualification/handoff2/fixtures/generated-campaign.v1.json");
const spec = JSON.parse(readFileSync(specPath,"utf8")).generator;
const sha = data => createHash("sha256").update(data).digest("hex");
function canonical(value) {
  if (value===null || typeof value!=="object") return JSON.stringify(value);
  if (Array.isArray(value)) return "["+value.map(canonical).join(",")+"]";
  return "{"+Object.keys(value).sort().map(k=>JSON.stringify(k)+":"+canonical(value[k])).join(",")+"}";
}
const hash = value=>sha(canonical(value));
const id = (namespace,key) => "s5."+Buffer.from(namespace,"hex").toString("base64url")+"."+Buffer.from(key).toString("base64url");
const ordered = values => [...values].sort((a,b)=>a.key<b.key?-1:a.key>b.key?1:0);
const native = (db,op,args) => orgTransaction(db,{op,...args});
const temp = mkdtempSync(join(tmpdir(),"sobol-graph-properties-"));
mkdirSync(receipts,{recursive:true});
const git = (...argv) => execFileSync("git",["--git-dir",join(temp,"objects.git"),...argv],{encoding:"utf8"}).trimEnd();
git("init","--bare","--quiet");
const byteDigests={};
const objects = Array.from({length:16},(_,i)=>{
  const bytes=Buffer.from("sobol graph property immutable reference "+i+"\n","utf8");
  const oid=execFileSync("git",["--git-dir",join(temp,"objects.git"),"hash-object","-w","--stdin"],{input:bytes,encoding:"utf8"}).trim();
  byteDigests[oid]=sha(bytes);
  assert.deepEqual(execFileSync("git",["--git-dir",join(temp,"objects.git"),"cat-file","blob",oid]),bytes);
  return oid;
});
function rng(seed,sequence) {
  let n=seed>>>0;
  const next=()=>{n^=n<<13;n^=n>>>17;n^=n<<5;return n>>>0;};
  for(let i=0;i<sequence*spec.maxCommands*8;i++)next();
  return xs=>xs[next()%xs.length];
}
function fields(key,kind,parent,extra={}) {
  return {key,kind,parent,text:null,state:null,refs:[],links:[],...extra};
}
function input(e) {
  const result={...e}; if(result.text===null)delete result.text;if(result.state===null)delete result.state;
  return result;
}
function makeSequence(seed,sequence) {
  const choose=rng(seed,sequence), oid=()=>choose(objects);
  const values=[
    fields("company","organization",null), fields("alpha","matryoshka","company"), fields("bravo","matryoshka","company"),
    fields("nested","matryoshka","alpha"), fields("one","order","nested"), fields("two","order","bravo"),
    fields("task","order","alpha",{links:[{rel:"input",to:"one"},{rel:"neighbor",to:"two"},{rel:"external",to:"foreign",external:"elsewhere"}]}),
    fields("artifact","artifact","one",{refs:[{kind:"artifact",oid:oid()}]}),
    fields("cost","budget","one",{state:"funded"}), fields("external-effect","effect","one",{state:"unknown"}),
    fields("lease","lease","one",{state:"active"}), fields("session","session","one",{refs:[{kind:"context",oid:oid()}]}),
  ];
  const plans=values.map(entity=>({op:"put",entity}));
  const present=new Map(values.map(e=>[e.key,e]));
  for(let i=plans.length;i<spec.maxCommands;i++){
    const ops=["change-text","replace-refs","reparent-leaf","update-links"];
    if(present.size<spec.maxNodes)ops.push("grow");
    const action=choose(ops.sort());
    let e;
    if(action==="grow"){
      const parent=choose(["alpha","bravo","nested"]);
      e=fields("added-"+i,choose(["order","artifact","knowledge"]),parent,{text:"seeded-"+i});
    }else{
      const chosen=choose([...present.values()].filter(e=>e.kind==="artifact"||e.kind==="order"||e.kind==="knowledge").sort((a,b)=>a.key.localeCompare(b.key,"en")));
      if(action==="change-text")e={...chosen,text:"revision "+i+" "+choose(["North","East","South"])};
      if(action==="replace-refs")e={...chosen,refs:[{kind:"artifact",oid:oid()}]};
      if(action==="reparent-leaf")e={...chosen,parent:choose(["alpha","bravo","nested"])};
      if(action==="update-links")e={...chosen,links:[{rel:"input",to:choose(["one","two","task"])},{rel:"external",to:"foreign",external:"elsewhere"}]};
    }
    present.set(e.key,e);plans.push({op:"put",entity:e});
  }
  return plans;
}
const withheldState=(kind,state,refs)=>{
  if(kind==="effect")return ["settled","cancelled","historical"].includes(state)?"historical":"reconcile";
  if(kind==="lease"||kind==="authority")return "ungranted";
  if(kind==="budget")return "unfunded";
  if(kind==="session")return refs.length?"portable":"unavailable";
  if(kind==="workspace")return "detached";
  return state;
};
function subtree(map,root) {
  const included=new Set();
  for(const e of map.values()){
    let at=e.key;
    while(at!==null && at!==root)at=map.get(at).parent;
    if(at===root)included.add(e.key);
  }
  return included;
}
function expectedView(map,namespace,sourceNamespace,keys,child=false) {
  return ordered([...map.values()].filter(e=>keys.has(e.key))).map(e=>{
    const externalParent=e.parent!==null&&!keys.has(e.parent);
    const links=[...e.links];
    if(externalParent)links.push({rel:"external-parent",to:e.parent,external:sourceNamespace});
    const parent=externalParent?null:e.parent;
    return {key:e.key,kind:e.kind,parent,parentId:parent===null?null:id(namespace,parent),id:id(namespace,e.key),origin:id(sourceNamespace,e.key),
      text:e.text,state:child?withheldState(e.kind,e.state,e.refs):e.state,refs:e.refs,
      links:links.map(l=>{
        const source=l.external??(!keys.has(l.to)?sourceNamespace:null);
        return {rel:l.rel,to:l.to,external:source!==null,source,id:source===null?id(namespace,l.to):null};
      })};
  });
}
function observed(view) {
  return ordered(view.entities).map(e=>({key:e.key,kind:e.kind,parent:e.parent,parentId:e.parentId,id:e.id,origin:e.origin,
    text:e.text??null,state:e.state??null,refs:e.refs,
    links:e.links.map(l=>({rel:l.rel,to:l.to,external:l.external,source:l.source??null,id:l.id}))}));
}
function runSequence(seed,seq) {
  const db=new DatabaseSync(":memory:");
  const plans=makeSequence(seed,seq), states=[new Map()], points=[], trace=[];
  const sourceBranch="source";
  const changes=()=>Number(db.prepare("SELECT total_changes() n").get().n);
  try{
    db.exec("PRAGMA foreign_keys=ON");
    for(const ddl of orgSchema)db.exec(ddl);
    const {namespace}=native(db,"init",{branch:sourceBranch});
    for(let i=0;i<plans.length;i++){
      const step=plans[i], next=new Map(states[i]);next.set(step.entity.key,structuredClone(step.entity));states.push(next);
      const command={branch:sourceBranch,expected:i,request:"put-"+i,entity:input(step.entity)};trace.push(command);
      assert.equal(native(db,"put",command).at,i+1);
      if(i+1>=12 && [12,19,27,plans.length].includes(i+1)){
        const rootKey=["alpha","bravo","nested",null][points.length];
        const request={branch:sourceBranch,expected:i+1,request:"checkpoint-"+i,root:rootKey,scope:"subtree"};
        const point=native(db,"checkpoint",request);
        assert.deepEqual(native(db,"checkpoint",request),point);
        points.push({root:rootKey,rev:i+1,digest:point.checkpoint});
      }
    }
    const semanticDigests=[];
    for(let rev=1;rev<states.length;rev++){
      const model=states[rev], expected=expectedView(model,namespace,namespace,new Set(model.keys()));
      const before=changes();db.exec("PRAGMA query_only=ON");
      const first=native(db,"replay",{branch:sourceBranch,at:rev});
      const again=native(db,"replay",{branch:sourceBranch,at:rev});
      assert.deepEqual(observed(first),expected,"fixed-cut canonical graph mismatch at "+rev);
      assert.equal(hash(observed(first)),hash(observed(again)),"repeat replay digest changed");
      assert.equal(changes(),before,"replay performed an SQL mutation");
      db.exec("PRAGMA query_only=OFF");semanticDigests.push(hash(expected));
    }
    const head=hash(observed(native(db,"view",{branch:sourceBranch})));
    const forks=[];
    for(let i=0;i<points.length;i++){
      const {root,rev,digest}=points[i], model=states[rev], selected=root===null?new Set(model.keys()):subtree(model,root);
      const changesBefore=changes();db.exec("PRAGMA query_only=ON");
      const snapshot=native(db,"export",{checkpoint:digest});
      const {digest:stored,...content}=snapshot;
      assert.equal(hash(content),stored,"exported canonical snapshot digest");
      assert.deepEqual(snapshot.entities.map(e=>e.key).sort(),[...selected].sort());
      assert.equal(changes(),changesBefore);db.exec("PRAGMA query_only=OFF");
      const branch="child-"+i, cmd={branch,request:"fork-"+i,checkpoint:digest};
      assert.deepEqual(native(db,"fork",cmd),native(db,"fork",cmd));
      const view=native(db,"view",{branch});
      const expected=expectedView(model,view.namespace,namespace,selected,true);
      assert.deepEqual(observed(view),expected,"fork failed origin/edge/reference remap for "+String(root));
      const originSet=new Set(expected.map(v=>v.origin)), childIds=new Set(expected.map(v=>v.id));
      assert.equal(originSet.size,expected.length);assert.equal(childIds.size,expected.length);
      assert.ok([...childIds].every(v=>!originSet.has(v)));
      const available=expected.find(e=>e.kind==="matryoshka")?.key??"company";
      native(db,"put",{branch,request:"independent-"+i,expected:0,entity:{key:"child-result",kind:"knowledge",parent:available,text:"child only"}});
      assert.equal(hash(observed(native(db,"view",{branch:sourceBranch}))),head,"writing child changed donor graph");
      assert.ok(!native(db,"view",{branch:sourceBranch}).entities.some(e=>e.key==="child-result"));
      assert.deepEqual(native(db,"export",{checkpoint:digest}),snapshot,"child write changed pinned donor snapshot");
      forks.push({root,revision:rev,checkpoint:digest,snapshotDigest:stored,semanticDigest:hash(expected),
        internalEdges:expected.flatMap(v=>v.links).filter(l=>!l.external).length,externalEdges:expected.flatMap(v=>v.links).filter(l=>l.external).length,
        gitRefs:expected.reduce((n,e)=>n+e.refs.length,0)});
    }
    return {seed,sequence:seq,commands:plans.length,replayChecks:semanticDigests.length,sourceDigest:head,scheduleDigest:hash(plans),
      cutDigest:hash(semanticDigests),forks};
  }catch(error){
    writeFileSync(join(receipts,"generated-counterexample.json"),JSON.stringify({seed,sequence:seq,generator:spec.algorithm,
      fullSequence:plans,prefixExecuted:trace,mismatch:error.message,stack:error.stack},null,2));
    throw error;
  }finally{db.close();}
}
const records=[];
try {
  for (const seed of spec.seedSet.filter(s=>selectSeed===undefined||s===Number(selectSeed))){
    for(let seq=0;seq<spec.sequencesPerSeed;seq++)if(selectSequence===undefined||seq===Number(selectSequence))records.push(runSequence(seed,seq));
    console.log("Qualified graph digest and link properties for seed "+seed);
  }
  assert.ok(records.length);
  const result={cases:["PROP-01","PROP-02"],invariants:["INV-01","INV-02","INV-03","INV-08"],sourceSha:execFileSync("git",["-C",source,"rev-parse","HEAD"],{encoding:"utf8"}).trim(),
    generator:spec.algorithm,fixtureSha256:sha(readFileSync(specPath)),sourceHashes:Object.fromEntries(["orgSchema.ts","orgTime.ts"].map(p=>[p,sha(readFileSync(modulePath(p)))])),
    harnessSha256:sha(readFileSync(new URL(import.meta.url))),objectByteDigests:byteDigests,readBoundary:"actual organization replay in SQLite query_only transactions; no provider or worker is enrolled at this layer",
    records};
  writeFileSync(join(receipts,"graph-properties.json"),JSON.stringify(result,null,2)+"\n");
  console.log(records.length+" schedules, "+records.reduce((n,r)=>n+r.replayChecks,0)+" fixed-cut graph digests, "+records.reduce((n,r)=>n+r.forks.length,0)+" independent forks.");
}finally{rmSync(temp,{recursive:true,force:true});}
