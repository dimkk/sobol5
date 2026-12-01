import assert from "node:assert/strict";
import {createHash,randomUUID} from "node:crypto";
import {execFileSync} from "node:child_process";
import {mkdirSync,readFileSync,rmSync,writeFileSync} from "node:fs";
import {dirname,join,resolve} from "node:path";
import {fileURLToPath,pathToFileURL} from "node:url";

const SOURCE="dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb";
const FIXTURE="32c93254ccd0504e4fff6fae7ae47ea7f1c3a0255de561ee8c5ebc3aa3abe999";
const hash=bytes=>createHash("sha256").update(bytes).digest("hex");
const digest=value=>hash(JSON.stringify(value));
const here=fileURLToPath(import.meta.url);
const git=(cwd,...args)=>execFileSync("git",["-C",cwd,...args],{encoding:"utf8"}).trim();

export function observe(f) {
  const {db,owner,actor,selector,scope,parentScope,parent,product,research,keeper,other,org,call,
         tx,provisionProgram,identify,structure,request,builder,cas,live,runOrg,historicalOrgGraph,key}=f;
  const target={...parentScope}, permission="sobol:read";
  const identity=()=>{const a=tx(identify(actor));assert.equal(a.owner,false);
    return {principal:digest(a.principal),epoch:a.epoch,order:digest(a.workOrder)};};
  const principal=identity();assert.equal(principal.order,digest(parent));
  const provision=op=>tx(provisionProgram("owner",{op,target:selector,requestId:randomUUID(),
    scope:target,expected:{policyRevision:cas().policyRevision},permissions:[permission]}));
  const shape=(readPoint,scope=target,id=parent)=>({scope,readPoint,args:{entityId:id}});
  const read=(who,input)=>call(db,who,"entity.get",input);
  function denied(who,input) {
    try {read(who,input);} catch(e) {assert.equal(e.code,"FORBIDDEN");return e.code;}
    assert.fail("out-of-scope or withdrawn read returned data");
  }
  const grant=provision("control.grant");
  const liveReply=read(actor,shape({mode:"live"}));assert.equal(liveReply.data.entity.id,parent);
  const h=liveReply.readPoint, requestAt=shape({mode:"at",branchId:h.branchId,commitSeq:h.commitSeq});
  const requestRef=digest(requestAt), reads=[], views={}, fixedReads=[];
  function positive(who) {
    const reply=read(who,requestAt);assert.deepEqual(reply.readPoint,h);assert.equal(reply.data.entity.id,parent);
    const {metrics,...publicEntity}=reply.data;
    const label=who===owner?"owner":"keeper";
    const view={payload:digest(reply.data),common:digest(publicEntity),metrics:digest(metrics),coverage:metrics.coverage};
    if(views[label])assert.deepEqual(view,views[label]);else views[label]=view;
    if(label==="keeper")assert.equal(metrics.coverage,"unavailable");
    fixedReads.push({reader:label,payload:view.payload});
    return view.common;
  }
  const data=positive(actor);
  function recorded(who,phase,receipt) {
    reads.push({phase,identity:who===owner?"owner":identity().principal,epoch:who===owner?null:identity().epoch,
      request:digest(requestAt),receipt});
  }
  recorded(actor,"granted",data);
  assert.equal(positive(owner),data);
  const foreign=denied(actor,shape(requestAt.readPoint,{...scope,rootId:research},research));
  const withdraw=provision("control.revoke");
  assert.deepEqual(identity(),principal);
  const oldDenied=denied(actor,requestAt),liveDenied=denied(actor,shape({mode:"live"}));
  recorded(actor,"revoked",oldDenied);
  const ownerAt=positive(owner);assert.equal(ownerAt,data);recorded(owner,"owner-after-revoke",ownerAt);
  const reinstate=provision("control.grant");
  assert.deepEqual(identity(),principal);const afterRegrant=positive(actor);assert.equal(afterRegrant,data);recorded(actor,"regranted",afterRegrant);
  assert.ok(grant.commitSeq<=h.commitSeq && h.commitSeq<withdraw.commitSeq && withdraw.commitSeq<reinstate.commitSeq);
  assert.ok(grant.policyRevision<withdraw.policyRevision && withdraw.policyRevision<reinstate.policyRevision);
  function guardian(revision) {
    const graph=runOrg(db,null,historicalOrgGraph(scope.branchId,revision));
    const links=graph.nodes.get(key(product)).links.filter(row=>row.rel==="guardian" && !row.external);
    assert.equal(links.length,1);return digest(links[0].to);
  }
  function delegateGrant() {
    const a=tx(identify(actor));
    const rows=db.prepare("SELECT principal,branch,root,permission,epoch FROM sobol_control_grants WHERE principal=? AND branch=? AND epoch=? AND permission=? ORDER BY root")
      .all(a.principal,scope.branchId,a.epoch,"sobol:work:delegate");
    assert.equal(rows.length,1);assert.equal(rows[0].root,key(parent));return digest(rows);
  }
  const delegating=delegateGrant(), oldGuardian=digest(key(keeper)),newGuardian=digest(key(org.advisorId));
  assert.notEqual(oldGuardian,newGuardian);assert.equal(guardian(h.branchRevision),oldGuardian);
  const grantCount=()=>db.prepare("SELECT count(*) n FROM sobol_delegation_grants WHERE parent_order=?").get(parent).n;
  const count=grantCount(), roles=[];
  const sample=phase=>roles.push({phase,retained:guardian(h.branchRevision),current:guardian(),identity:identity(),grant:delegateGrant(),children:grantCount()});
  sample("assigned");
  const foreignDelegation=call(db,actor,"workOrder.delegate",request(other));
  assert.equal(foreignDelegation.error.code,"SCOPE_MISMATCH");
  structure({action:"set_guardian",moduleRootId:product,guardianId:org.advisorId});
  assert.equal(guardian(),newGuardian);assert.equal(guardian(h.branchRevision),oldGuardian);
  assert.deepEqual(identity(),principal);assert.equal(delegateGrant(),delegating);
  sample("reassigned");
  const refusedIntent=request(builder);
  const refused=call(db,actor,"workOrder.delegate",refusedIntent);
  assert.equal(refused.status,"rejected");assert.equal(refused.error.code,"FORBIDDEN");assert.equal(grantCount(),count);sample("refused");
  assert.equal(positive(owner),data);
  structure({action:"set_guardian",moduleRootId:product,guardianId:keeper});
  assert.deepEqual(identity(),principal);assert.equal(delegateGrant(),delegating);assert.equal(guardian(),oldGuardian);
  const allowedIntent=request(builder);assert.deepEqual(allowedIntent.args,refusedIntent.args);
  assert.deepEqual(allowedIntent.scope,refusedIntent.scope);assert.notEqual(allowedIntent.requestId,refusedIntent.requestId);
  const allowed=call(db,actor,"workOrder.delegate",allowedIntent);
  assert.equal(allowed.status,"succeeded");assert.ok(allowed.resultRef.id);assert.equal(grantCount(),count+1);sample("restored");
  assert.equal(positive(owner),data);assert.equal(digest(requestAt),requestRef);
  const report={format:"sobol.h2.grant-history-observation.v1",source:SOURCE,layer:"native-component",installed:false,
    productTree:git(f.root,"rev-parse","HEAD:product"),lockSha256:hash(readFileSync(join(f.root,"platform/greenfield/candidate.lock.json"))),
    fixtureSha256:FIXTURE,observerSha256:hash(readFileSync(here)),nodeSha256:hash(readFileSync(process.execPath)),
    request:requestRef,principal,cut:{sequence:h.commitSeq,revision:h.branchRevision,branch:digest(h.branchId)},
    read:{grant:grant.commitSeq,revoke:withdraw.commitSeq,regrant:reinstate.commitSeq,policy:[grant.policyRevision,withdraw.policyRevision,reinstate.policyRevision],
      subject:data,views,fixedReads,checks:reads,outcomes:["allowed",oldDenied,"owner-allowed","allowed"],liveDenied,foreign},
    role:{retained:oldGuardian,changed:newGuardian,restored:guardian(),checks:roles,grant:delegating,scope:digest(allowedIntent.scope),
      arguments:digest(allowedIntent.args),receipts:[digest(refused),digest(allowed)],outcomes:[refused.error.code,allowed.status],children:[count,count,count+1]}};
  assertObservation(report);
  const controls=[
    r=>r.cut.sequence=r.read.grant-1,r=>r.read.revoke=r.cut.sequence,r=>r.read.policy.reverse(),
    r=>r.read.checks[1].receipt=r.read.subject,r=>r.read.checks[2].receipt="other data",
    r=>r.read.checks[3].epoch++,r=>r.read.checks[1].request="different request",
    r=>r.role.checks[1].current=r.role.retained,r=>r.role.checks[1].retained=r.role.changed,
    r=>r.role.checks[2].grant="another grant",r=>r.role.checks[2].children++,
    r=>r.role.outcomes[0]="succeeded",r=>r.role.checks.pop(),r=>r.read.fixedReads[0].payload="wrong response",r=>r.read.views.keeper.metrics=r.read.views.owner.metrics];
  for(const alter of controls){const wrong=structuredClone(report);alter(wrong);assert.throws(()=>assertObservation(wrong));}
  report.rejectedSubstitutions=controls.length;
  writeFileSync(f.result,JSON.stringify(report)+"\n",{flag:"wx",mode:0o600});
}

function assertObservation(r) {
  const {read,role,principal,cut}=r;
  const h=/^[0-9a-f]{64}$/;
  assert.ok(h.test(read.subject)&&h.test(r.request)&&h.test(principal.principal)&&h.test(principal.order));
  assert.ok(Number.isInteger(principal.epoch) && read.grant<=cut.sequence && cut.sequence<read.revoke && read.revoke<read.regrant);
  assert.ok(read.policy[0]<read.policy[1] && read.policy[1]<read.policy[2]);
  assert.equal(read.views.keeper.coverage,"unavailable");
  assert.notEqual(read.views.owner.metrics,read.views.keeper.metrics);
  assert.equal(read.views.keeper.common,read.subject);assert.equal(read.views.owner.common,read.subject);
  assert.ok(read.fixedReads.filter(x=>x.reader==="keeper").length>=2 && read.fixedReads.filter(x=>x.reader==="owner").length>=3);
  assert.ok(read.fixedReads.every(x=>read.views[x.reader].payload===x.payload));
  assert.equal(read.foreign,"FORBIDDEN");assert.equal(read.liveDenied,"FORBIDDEN");
  assert.deepEqual(read.checks.map(v=>v.phase),["granted","revoked","owner-after-revoke","regranted"]);
  assert.deepEqual(read.checks.map(v=>v.receipt),[read.subject,"FORBIDDEN",read.subject,read.subject]);
  for(const v of read.checks){assert.equal(v.request,r.request);
    assert.equal(v.identity,v.phase==="owner-after-revoke"?"owner":principal.principal);
    assert.equal(v.epoch,v.phase==="owner-after-revoke"?null:principal.epoch);}
  assert.deepEqual(role.checks.map(v=>v.phase),["assigned","reassigned","refused","restored"]);
  assert.notEqual(role.retained,role.changed);assert.equal(role.restored,role.retained);
  assert.deepEqual(role.checks.map(v=>v.current),[role.retained,role.changed,role.changed,role.retained]);
  for(const v of role.checks){assert.equal(v.retained,role.retained);assert.equal(v.grant,role.grant);assert.deepEqual(v.identity,principal);}
  const n=role.checks[0].children;assert.deepEqual(role.checks.map(v=>v.children),[n,n,n,n+1]);
  assert.deepEqual(role.outcomes,["FORBIDDEN","succeeded"]);
}

if(process.argv[1] && resolve(process.argv[1])===here) {
  const root=resolve(process.argv[2]),result=resolve(process.argv[3]);
  assert.equal(git(root,"rev-parse","HEAD"),SOURCE);
  const folder=join(root,"product/apps/server/src/sobol"), fixture=readFileSync(join(folder,"officeProgram.test.ts"),"utf8");
  assert.equal(hash(fixture),FIXTURE);
  function anchor(s) {const i=fixture.indexOf(s);assert.ok(i>=0 && i===fixture.lastIndexOf(s),"missing or ambiguous stock fixture section");return i;}
  // Use the unchanged, scheduled native test setup through its genuine successful role assignment.
  const helpers=fixture.slice(0,anchor('test("one bootstrap survives'));
  const setup=fixture.slice(anchor('test("a bound module keeper delegates'),anchor('    const req=request(builder),success=call'));
  const observer="import {observe} from "+JSON.stringify(pathToFileURL(here).href)+";\nimport {identify} from './officeAuthority.ts';\n";
  const invocation="    observe({db,owner,actor,selector,scope,parentScope,parent,product,research,keeper,other,org,call,tx,provisionProgram,identify,structure,request,builder,cas,live,runOrg,historicalOrgGraph,key,root:"+JSON.stringify(root)+",result:"+JSON.stringify(result)+"});\n";
  const file=join(folder,"grant-history-observer-"+randomUUID()+".test.ts");
  mkdirSync(dirname(result),{recursive:true});
  try {
    writeFileSync(file,observer+helpers+setup+invocation+"  } finally {db.close();rmSync(directory,{recursive:true,force:true});}\n});\n",{flag:"wx"});
    execFileSync(process.execPath,["--test","--test-reporter=tap",file],{stdio:"inherit"});
    const report=JSON.parse(readFileSync(result));assert.equal(report.source,SOURCE);
    console.log(JSON.stringify({format:report.format,source:SOURCE,observationSha256:hash(readFileSync(result)),layer:report.layer,
      readOutcomes:report.read.outcomes,roleOutcomes:report.role.outcomes,childCounts:report.role.children}));
  } finally {rmSync(file,{force:true});}
}
