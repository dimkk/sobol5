import assert from "node:assert/strict";
import {randomUUID,createHash} from "node:crypto";
import {writeFile,mkdir} from "node:fs/promises";
import {cpus,arch,release,totalmem} from "node:os";
import {join} from "node:path";
import {setTimeout as sleep} from "node:timers/promises";
import {seedOffice,watchSocket} from "./office_browser_profile.mjs";

const clock=()=>Number(process.hrtime.bigint())/1e6;
function stats(data){
  const sorted=[...data].sort((a,b)=>a-b),pct=q=>sorted.length?sorted[Math.ceil(q*sorted.length)-1]:null;
  return {samples:sorted.length,p50:pct(.5),p95:pct(.95),p99:pct(.99),max:sorted.at(-1)??null};
}
async function save(dir,name,data){await writeFile(join(dir,name),JSON.stringify(data,null,2)+"\n");}

// Attribute a terminal reply to the phase in which the browser submitted its request.
const rpcSampleLimit=256;
function browserRpcProfile(phase){
  const phases=new Map();
  return {
    start(tag,operation){
      const name=phase();
      if(!phases.has(name))phases.set(name,new Map());
      const rows=phases.get(name);
      const procedure=tag==="sobol.officeObserve"?tag:tag+"/"+(typeof operation==="string"?operation:"unknown");
      if(!rows.has(procedure))rows.set(procedure,{sent:0,completed:0,disconnected:0,failed:0,refused:0,
        totalMs:0,maxMs:null,samples:[]});
      const row=rows.get(procedure);
      row.sent++;
      return row;
    },
    finish(row,exit,elapsed){
      row.completed++;
      if(exit?._tag!=="Success")row.failed++;
      else if(exit.value?.error||exit.value?.status==="rejected")row.refused++;
      if(elapsed===null)return;
      row.totalMs+=elapsed;
      row.maxMs=row.maxMs===null?elapsed:Math.max(row.maxMs,elapsed);
      if(row.samples.length<rpcSampleLimit)row.samples.push(elapsed);
    },
    report(){
      return Array.from(phases,([phase,rows])=>({phase,procedures:Array.from(rows,([procedure,row])=>({
        procedure,sent:row.sent,completed:row.completed,nonSuccessExits:row.failed,
        applicationRefusals:row.refused,disconnectedBeforeExit:row.disconnected,
        outstanding:row.sent-row.completed-row.disconnected,
        roundTripMs:row.maxMs===null?null:{mean:row.totalMs/row.completed,max:row.maxMs,
          firstCompleted:stats(row.samples)}
      }))}));
    }
  };
}

export async function measureHistorical(query,scope,firstCommitSeq,head,target,actualCount){
  const cuts=[.1,.4,.8,.95].map(f=>firstCommitSeq+Math.floor(f*actualCount)).filter(c=>c<=head);
  const samples=[],compare=[],wire=[],distinctPairs=[];
  // Keep the five original same-cut calls for continuity. Measure additional
  // forward and reverse cuts independently of the modulo used for events.read.
  const pairs = [[0,1],[0,2],[0,3],[3,0],[1,3]];
  async function readHead() {
    const current=await query("events.read",scope,{afterCommitSeq:head},{mode:"live"},{limit:1});
    assert(!current.error,current.error?.code);
    assert.equal(current.readPoint.branchId,scope.branchId);
    assert.equal(current.readPoint.commitSeq,head);
    assert.deepEqual(current.data.events,[]);
    return current.readPoint;
  }
  const beforeReads=await readHead();
  for(let i=0;i<20;i++){
    const cut=cuts[i%cuts.length],at={mode:"at",branchId:scope.branchId,commitSeq:cut};
    const before=clock(),result=await query("events.read",scope,{afterCommitSeq:Math.max(firstCommitSeq,cut-120)},at,{limit:50});
    const elapsed=clock()-before;assert(!result.error,result.error?.code);
    assert.equal(result.readPoint.commitSeq,cut);
    assert(result.data.events.every(e=>e.commitSeq<=cut));
    samples.push(elapsed);wire.push(Buffer.byteLength(JSON.stringify(result)));
    if(i%4===0){
      const from={mode:"at",branchId:scope.branchId,commitSeq:cuts[0]},t=clock();
      const view=await query("compare",scope,{left:{scope,readPoint:from},right:{scope,readPoint:at},dimensions:["structure","state"]},at,{limit:50});
      assert(!view.error,view.error?.code);compare.push(clock()-t);
      assert.equal(view.data.leftReadPoint.commitSeq,from.commitSeq);assert.equal(view.data.rightReadPoint.commitSeq,cut);
      const [li,ri]=pairs[i/4];
      const left={...from,commitSeq:cuts[li]},right={...from,commitSeq:cuts[ri]};
      assert.notEqual(left.commitSeq,right.commitSeq);
      const start=clock();
      const distinct=await query("compare",scope,{left:{scope,readPoint:left},right:{scope,readPoint:right},dimensions:["structure","state"]},left,{limit:50});
      const elapsedMs=clock()-start;
      assert(!distinct.error,distinct.error?.code);
      assert.equal(distinct.readPoint.commitSeq,left.commitSeq);
      for(const [observed,requested] of [[distinct.data.leftReadPoint,left],[distinct.data.rightReadPoint,right]]){
        assert.equal(observed.branchId,requested.branchId);
        assert.equal(observed.commitSeq,requested.commitSeq);
      }
      const body=JSON.stringify(distinct);
      distinctPairs.push({left:distinct.data.leftReadPoint,right:distinct.data.rightReadPoint,elapsedMs,
        responseBytes:Buffer.byteLength(body),responseSha256:createHash("sha256").update(body).digest("hex")});
    }
  }
  const afterReads=await readHead();
  assert.deepEqual(afterReads,beforeReads);
  return {target,successfullyCommittedNativeCommands:actualCount,cuts,eventsReadMs:stats(samples),compareMs:stats(compare),
    distinctCompareMs:stats(distinctPairs.map(pair=>pair.elapsedMs)),distinctPairs,beforeReads,afterReads,bytes:stats(wire)};
}

export async function runOfficePressure({browser,context,ownerRpc,origin,outputDirectory,historyMinutes=80}){
  assert(["127.0.0.1","localhost","[::1]"].includes(new URL(origin).hostname));
  await mkdir(outputDirectory,{recursive:true});
  const fixture=await seedOffice(ownerRpc,null,4),scope={...fixture.scope,rootId:fixture.advisor,extent:"self"};
  const query=(op,selector,args={},point={mode:"live"},page)=>ownerRpc("sobol.officeQuery",{operation:op,input:{
    scope:selector,args,readPoint:point,...(page?{page}:{})}});
  const branches=async()=>{const result=await query("branches.list",fixture.scope,{},undefined,{limit:200});
    assert(!result.error);return result.data.items.find(b=>b.id===scope.branchId);};
  let expected=fixture.last,head=fixture.lastCommitSeq,count=0;
  const seal=createHash("sha256"),phaseCounts={},checks={},history=[],phases=[],participants=[],baselines=[];
  const permanentIdentities=new Set([fixture.advisor,fixture.guardian,fixture.deep,...fixture.workers]);
  let browserPhase="startup";
  const browserProfiles=[];
  const manifest={schemaVersion:"sobol.office-pressure.v1",scope,seed:4387,
    fixture:{permanentIdentities:permanentIdentities.size,nativeMutations:fixture.mutationCount,commitSeq:fixture.lastCommitSeq},hardware:{os:release(),arch:arch(),
    cpu:cpus()[0]?.model,logicalCpus:cpus().length,ramBytes:totalmem(),browser:browser.version(),dpr:1,network:"private Linux loopback",
    viewport:{width:1280,height:720},mode:"paused native control writer and authenticated Office table clients"},
    thresholds:{steady:50,burst:500,burstSeconds:10,clients:5,frameBytes:65536,localMs:1000,scoped10kMs:2000,overheadPct:5},
    phases,checks,history,baselines,phaseCounts};
  const stopClients=async()=>{for(const entry of participants.splice(0))await entry.context.close();};
  const command=async(label)=>{
    const requestId=randomUUID(),submitted=clock();
    const reply=await ownerRpc("sobol.officeCommand",{operation:"scope.pause",input:{scope,expected,requestId,args:{reason:"Qualification "+label}}});
    const ack=clock();
    assert.equal(reply.status,"succeeded",reply.error?.code??"native write failed");
    assert.equal(reply.requestId,requestId);assert(Number.isSafeInteger(reply.commitSeq)&&reply.commitSeq>0);
    count++;head=Math.max(head,reply.commitSeq);phaseCounts[label]=(phaseCounts[label]??0)+1;
    seal.update(requestId+" "+reply.operationId+" "+reply.commitSeq+"\n");
    return {seq:reply.commitSeq,submitted,ack,revision:reply.branchRevision};
  };
  const bootstrap=await command("initial-pause");
  const current=await branches();assert(current);
  expected={branchRevision:bootstrap.revision,activationGeneration:current.activationGeneration,policyRevision:current.policyRevision};
  // Pausing the already-paused scoped identity creates a new durable operation receipt with stable CAS.
  const again=await command("confirm-paused");
  assert.equal(again.revision,expected.branchRevision);
  async function baseline(n,name){
    if(participants.length)browserPhase=name;
    const values=[];
    for(let i=0;i<n;i++){const item=await command(name);values.push(item.ack-item.submitted);}
    baselines.push({name,clients:participants.length,...stats(values)});return values;
  }
  async function addClients(){
    const state=await context.storageState();
    for(let i=0;i<5;i++){
      const next=await browser.newContext({storageState:state,viewport:{width:1280,height:720},deviceScaleFactor:1});
      const profile=browserRpcProfile(()=>browserPhase);
      browserProfiles.push({client:i+1,slowed:i===4,profile});
      const tab=await next.newPage(),wire=watchSocket(tab,profile),visible=[];
      const cdp=await next.newCDPSession(tab);
      if(i===4)await cdp.send("Emulation.setCPUThrottlingRate",{rate:6});
      await tab.exposeFunction("__officePressureObserved",seq=>{
        if(Number.isSafeInteger(seq)&&seq>=0&&(!visible.length||visible.at(-1).seq<seq))visible.push({seq,at:clock()});
      });
      await tab.addInitScript(()=>{
        const read=()=>{
          const raw=document.querySelector('[data-testid="office-commit"]')?.textContent;
          if(raw&&/^\d+$/.test(raw))void window.__officePressureObserved(Number(raw)).catch(()=>{});
        };
        new MutationObserver(read).observe(document,{subtree:true,childList:true,characterData:true});
      });
      const url=new URL("/office/"+encodeURIComponent(scope.organizationId),origin);
      url.searchParams.set("root",scope.rootId);url.searchParams.set("branch",scope.branchId);url.searchParams.set("view","table");
      await tab.goto(url.href);await tab.getByRole("table").first().waitFor();
      wire.ready=true;
      participants.push({context:next,tab,wire,visible,slowed:i===4});
    }
  }
  async function pace(rate,seconds,name){
    browserPhase=name;
    const start=clock(),end=start+seconds*1000,sent=[],active=new Set();
    let scheduled=0,skipped=0,failed=null,backlog=0;
    while(clock()<end&&!failed){
      const due=Math.min(rate*seconds,Math.floor((clock()-start)*rate/1000)+1);
      while(scheduled<due){
        scheduled++;
        if(active.size>=64){skipped++;continue;}
        const pending=command(name).then(r=>{sent.push(r);},e=>{failed=String(e);}).finally(()=>active.delete(pending));
        active.add(pending);backlog=Math.max(backlog,active.size);
      }
      await sleep(Math.max(0,Math.min(8,start+scheduled*1000/rate-clock())));
    }
    await Promise.all(active);
    skipped+=rate*seconds-scheduled;
    if(failed)throw Error(name+" writer failed: "+failed);
    assert(sent.length>0);
    const final=Math.max(...sent.map(s=>s.seq)),records=[];
    for(const client of participants){
      const deadline=clock()+15000;
      while((client.visible.at(-1)?.seq??0)<final&&clock()<deadline)await sleep(10);
      let cursor=0;const values=[],ackToCallback=[],sorted=[...sent].sort((a,b)=>a.seq-b.seq);
      for(const write of sorted){
        while(cursor<client.visible.length&&client.visible[cursor].seq<write.seq)cursor++;
        if(cursor<client.visible.length){
          const visible=client.visible[cursor].at;
          values.push(visible-write.submitted);
          // The observer callback and the RPC reply can arrive in either order.
          // This interval includes browser-to-receiver delivery.
          ackToCallback.push(visible-write.ack);
        }
      }
      records.push({slowed:client.slowed,observedEligible:values.length,submitToVisibleMs:stats(values),
        ackToDomCallbackMs:stats(ackToCallback),renderedThrough:client.visible.at(-1)?.seq,
        observedDomCuts:client.visible.length,streamSubscriptions:client.wire.observeRequests,maxFrameBytes:client.wire.maxFrameBytes});
    }
    const duration=(Math.max(...sent.map(r=>r.ack))-start)/1000;
    const stamps=sent.map(r=>r.ack).sort((a,b)=>a-b);let left=0,best=0;
    for(let right=0;right<stamps.length;right++){while(stamps[right]-stamps[left]>=seconds*1000)left++;best=Math.max(best,right-left+1);}
    const outcome={name,latencyClock:"Receiver process.hrtime at RPC submission, successful reply and delivered DOM observer callback",
      maxAcksInTargetWindow:best,targetRate:rate,seconds,scheduled:rate*seconds,skipped,successful:sent.length,committedThrough:final,
      outstandingPeak:backlog,throughputPerSecond:sent.length/Math.max(seconds,duration),ackMs:stats(sent.map(s=>s.ack-s.submitted)),clients:records};
    phases.push(outcome);await save(outputDirectory,"office-load-progress.json",manifest);
    return outcome;
  }
  try{
    const pre=await baseline(80,"headless-before");
    await addClients();
    const live=await baseline(80,"five-clients");
    const steady=await pace(50,30,"steady");
    const burst=await pace(500,10,"burst");
    await stopClients();
    const post=await baseline(80,"headless-after"),base=stats([...pre,...post]);
    manifest.medianWriterOverheadPct=100*(stats(live).p50/base.p50-1);
    checks.writerOverhead=manifest.medianWriterOverheadPct<=5;
    checks.fanout=[steady,burst].every(p=>p.skipped===0&&p.successful===p.scheduled&&p.maxAcksInTargetWindow>=p.targetRate*p.seconds&&
      p.clients.every(c=>c.observedEligible===p.successful&&c.renderedThrough>=p.committedThrough&&c.streamSubscriptions>0&&
        c.submitToVisibleMs.p95<=1000&&c.maxFrameBytes<=65536));
    // The steady and burst phases generate real journal entries; extend the same history through the same RPC.
    const deadline=clock()+historyMinutes*60000;
    for(const target of [10000,100000,1000000]){
      while(count<target&&clock()<deadline){
        const quantity=Math.min(32,target-count);
        await Promise.all(Array.from({length:quantity},()=>command("history")));
        if(count%10016<32)await save(outputDirectory,"office-history-progress.json",{...manifest,committed:count,lastSeq:head});
      }
      if(count<target){history.push({target,reached:false,committed:count,reason:"receiver time budget exhausted"});break;}
      history.push(await measureHistorical(query,scope,fixture.lastCommitSeq,head,target,count));
      await save(outputDirectory,"office-history-progress.json",manifest);
    }
    checks.history10k=history.some(h=>h.target===10000&&h.eventsReadMs?.p95<=2000);
    checks.volumeReports=[100000,1000000].every(target=>history.some(h=>h.target===target&&h.eventsReadMs?.samples>0));
    manifest.checks=checks;return manifest;
  }finally{
    await stopClients();
    manifest.browserRpcProfile={scope:"Office tab WebSockets at /ws",phaseAt:"request submission",
      latency:"observed request to terminal Exit; open subscriptions have no unary latency",
      unarySampleLimitPerClientPhaseProcedure:rpcSampleLimit,
      clients:browserProfiles.map(({client,slowed,profile})=>({client,slowed,phases:profile.report()}))};
    manifest.durableReceipts=count;manifest.completedAtCommitSeq=head;manifest.receiptSequenceSha256=seal.digest("hex");
    await save(outputDirectory,"office-pressure.json",manifest);
  }
}
