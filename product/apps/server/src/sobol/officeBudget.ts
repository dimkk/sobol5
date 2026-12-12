import {randomUUID} from "node:crypto";
import type {SobolInput} from "@t3tools/contracts/sobol-office";
import {canonical,historicalOrgGraph,instanceId,recordOfficeBudget,type Graph} from "./orgTime.ts";
import {authorize,contains,fail,hash,identify,keyOf,rows,type Actor,type Program,type Scope} from "./officeAuthority.ts";
import {publishNative} from "./officeNativeHistory.ts";
import type {Change} from "./officeProgram.ts";

type Amount=SobolInput<"budget.allocate">["args"]["amount"];
type TokenRates = { inputTokenMinorUnits: number; outputTokenMinorUnits: number };
type Tariff = TokenRates & { maxWallMs?: number; modelRates?: Record<string,TokenRates> };
export type DispatchCeiling = { inputTokens: number; outputTokens: number; wallTimeMs: number };
type Account={loopbackOnly?:true;key:string;subject:string;source:string|null;revision:number;currency:string|null;
  limit:Amount;spent:Amount;reserved:Amount;inputRate:number;outputRate:number;branch:string;maxWallMs?:number;modelRates?:Record<string,TokenRates>};
type Dimensions={money:number|null;tokens:number|null;wallTimeMs:number|null};
const dimensions=["money","tokens","wallTimeMs"] as const;
const none=(v:Amount):Amount=>({money:v.money?{minorUnits:0,currency:v.money.currency}:null,tokens:v.tokens===null?null:0,wallTimeMs:v.wallTimeMs===null?null:0});
const numbers=(v:Amount):Dimensions=>({money:v.money?.minorUnits??null,tokens:v.tokens,wallTimeMs:v.wallTimeMs});
function calc(a:Amount,b:Amount,coefficient:1|-1):Amount{
  const x=numbers(a),y=numbers(b),z:Dimensions={...x};
  if(a.money?.currency!==b.money?.currency)fail("INVALID_ARGUMENT","Currency and resource dimensions must match.");
  for(const k of dimensions){
    if((x[k]===null)!==(y[k]===null))fail("INVALID_ARGUMENT","Resource dimensions must match.");
    if(x[k]===null)continue;
    const v=x[k]!+coefficient*y[k]!;
    if(!Number.isSafeInteger(v)||v<0)fail("INSUFFICIENT_BUDGET","Insufficient available balance.");
    z[k]=v;
  }
  return {money:a.money?{currency:a.money.currency,minorUnits:z.money!}:null,tokens:z.tokens,wallTimeMs:z.wallTimeMs};
}
const free=(a:Account)=>calc(calc(a.limit,a.reserved,-1),a.spent,-1);
export function officeAccounts(g:Graph):Account[]{
  const result:Account[]=[];
  for(const e of g.nodes.values()){
    if(e.kind!=="budget"||e.state!=="funded"||!e.text?.startsWith('{"officeBudget":'))continue;
    const a=JSON.parse(e.text).officeBudget as Account;
    if(a.branch===g.branch&&a.key===e.key&&a.subject===e.parent)result.push(a);
  }
  return result;
}
function* put(g:Graph,a:Account){
  return yield* recordOfficeBudget(g,a.key,a.subject,JSON.stringify({officeBudget:a}));
}
function account(g:Graph,id:string,scope:Scope){
  const a=officeAccounts(g).find(v=>instanceId(g.namespace,v.key)===id);
  const root=keyOf(g,scope.rootId);
  if(!a || (scope.extent==="self"?root!==a.subject:!contains(g,root,a.subject)))fail("FORBIDDEN","Budget account is unavailable in this scope.");
  return a;
}
function positive(a:Amount){return dimensions.some(k=>(numbers(a)[k]??0)>0);}
function walletLookup(wallets: Account[]) {
  const bySubject = new Map<string, Account | null>();
  for (const wallet of wallets) {
    bySubject.set(wallet.subject, bySubject.has(wallet.subject) ? null : wallet);
  }
  return (g: Graph, subject: string | null): Account | undefined => {
    while (subject !== null) {
      const account = bySubject.get(subject);
      if (account === null) fail("INVALID_ARGUMENT", "An order requires one unambiguous active envelope.");
      if (account) return account;
      subject = g.nodes.get(subject)?.parent ?? null;
    }
    return undefined;
  };
}

export function* officeBudgetReady(g: Graph, scope: Scope): Program<boolean> {
  if (scope.branchId !== g.branch) return false;
  const root = keyOf(g, scope.rootId) ?? [...g.nodes.values()].find(e => e.parent === null)?.key ?? null;
  const nearest = walletLookup(officeAccounts(g));
  const funded = (subject: string | null) => {
    const wallet = nearest(g, subject);
    if (!wallet) return false;
    const available = free(wallet);
    return positive(available) && dimensions.every(k => numbers(available)[k] !== 0);
  };
  if (scope.extent === "self") return funded(root);
  let hasOrders = false;
  for (const order of g.nodes.values()) {
    if (order.kind !== "order" || !contains(g, root, order.key)) continue;
    hasOrders = true;
    if (funded(order.key)) return true;
  }
  return !hasOrders && funded(root);
}
export function* transferBudget(actor:Actor,g:Graph,scope:Scope,args:SobolInput<"budget.allocate">["args"]|SobolInput<"budget.adjust">["args"],policy:number,delegation?:{parent:string;child:string}):Program<Change>{
  const target=args.targetScope;
  if(target.organizationId!==scope.organizationId)fail("FORBIDDEN","Funding cannot cross organizations.");
  yield* publishNative(target.branchId);
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=?",target.branchId,target.organizationId);
  if(!branch)fail("FORBIDDEN","Target scope is unavailable.");
  const dest=g.branch===target.branchId?g:yield* historicalOrgGraph(target.branchId);
  const adjust="targetBudgetId" in args;
  if(!delegation)yield* authorize(actor,branch,target,adjust?"sobol:budget:adjust":"sobol:budget:allocate",dest);
  if(args.targetExpected.policyRevision!==policy)fail("POLICY_CHANGED","Target policy changed.");
  if(args.targetExpected.activationGeneration!==branch.generation)fail("GENERATION_CHANGED","Target generation changed.");
  if(args.targetExpected.branchRevision!==dest.at)fail("STALE_REVISION","Target branch advanced.");
  const src=account(g,args.sourceBudgetId,scope);
  if(src.revision!==args.sourceBudgetRevision)fail("STALE_REVISION","Source budget advanced.");
  const subject=keyOf(dest,target.rootId)??[...dest.nodes.values()].find(e=>e.parent===null)?.key;
  if(!subject)fail("SCOPE_MISMATCH","Target scope has no canonical root.");
  if(g.branch===dest.branch&&!contains(g,src.subject,subject)){
    const [native]=delegation?yield* rows("SELECT 1 FROM sobol_delegation_grants WHERE work_order=? AND parent_order=? AND state='active'",
      instanceId(g.namespace,subject),instanceId(g.namespace,src.subject)):[];
    if(!native||delegation?.parent!==src.subject||delegation.child!==subject)fail("SCOPE_MISMATCH","Funding must follow the scoped source relationship.");
  }
  if(g.branch!==dest.branch){
    const [lineage]=yield* rows(`WITH RECURSIVE path(branch) AS (
      SELECT ? UNION SELECT p.branch FROM path JOIN sobol_org_branches b ON b.branch=path.branch JOIN sobol_org_points p ON p.digest=b.base
    ) SELECT 1 FROM path WHERE branch=?`,dest.branch,g.branch);
    // A recovered production root has an imported snapshot, while its fresh
    // spendable budget must come from this receiver's local owner account.
    let recoveredRoot = false;
    if (!lineage && actor.owner && scope.rootId===null && target.rootId===null && scope.extent==="subtree" && target.extent==="subtree" && src.source===null) {
      const fromRoots=[...g.nodes.values()].filter(e=>e.kind==="organization" && e.parent===null);
      const toRoots=[...dest.nodes.values()].filter(e=>e.kind==="organization" && e.parent===null);
      if(fromRoots.length===1 && fromRoots[0]!.key===src.subject && toRoots.length===1 && toRoots[0]!.key===subject) {
        const [installed]=yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_host_activations'");
        if(installed){
          const [confirmed]=yield* rows(`SELECT 1 FROM sobol_host_activations a
            JOIN sobol_control_branches b ON b.branch=a.branch JOIN sobol_control_branches s ON s.org=b.org
            JOIN sobol_org_branches o ON o.branch=s.branch WHERE a.branch=? AND s.branch=? AND
            a.principal=? AND s.creator=? AND b.creator=? AND o.base IS NULL AND o.imported IS NULL`,
            dest.branch,g.branch,actor.principal,actor.principal,actor.principal);
          recoveredRoot=!!confirmed;
        }
      }
    }
    if(!lineage && !recoveredRoot)fail("SCOPE_MISMATCH","Target has no authorized funding relationship to this source.");
    const origins=new Set([...g.nodes.values()].filter(e=>contains(g,src.subject,e.key)).map(e=>e.origin));
    let node=dest.nodes.get(subject);
    while(node && !origins.has(node.origin))node=node.parent===null?undefined:dest.nodes.get(node.parent);
    if(!node && !recoveredRoot)fail("SCOPE_MISMATCH","Target has no scoped funding relationship to this account.");
  }
  let dst:Account;
  if(adjust){
    dst=account(dest,args.targetBudgetId,target);
    if(dst.source!==args.sourceBudgetId||dst.subject!==subject)fail("SCOPE_MISMATCH","Target has another funding relationship.");
    if(dst.revision!==args.targetBudgetRevision)fail("STALE_REVISION","Target budget advanced.");
    const oldFree=free(dst);
    // Move only available units. Spent, reserved and unknown obligations
    // remain charged to their original account.
    const newFree=calc(calc(args.newLimit,dst.reserved,-1),dst.spent,-1);
    const sourceFree=calc(calc(free(src),oldFree,1),newFree,-1);
    src.limit=calc(calc(sourceFree,src.spent,1),src.reserved,1);
    dst.limit=args.newLimit;dst.revision++;
  }else{
    if(officeAccounts(dest).some(a=>a.subject===subject))fail("INVALID_ARGUMENT","Target already has an active account; adjust its existing allocation.");
    if(!positive(args.amount))fail("INVALID_ARGUMENT","Allocation is empty.");
    calc(free(src),args.amount,-1);src.limit=calc(src.limit,args.amount,-1);
    dst={...src,key:randomUUID(),subject,source:args.sourceBudgetId,revision:1,branch:dest.branch,limit:args.amount,
      spent:none(args.amount),reserved:none(args.amount)};
  }
  src.revision++;
  const debit=yield* put(g,src);
  const next=g.branch===dest.branch?yield* historicalOrgGraph(g.branch,debit.at):dest;
  const credit=yield* put(next,dst);
  const [source]=yield* rows("SELECT generation FROM sobol_control_branches WHERE branch=?",g.branch);
  return {scope:target,rev:credit.at,kind:"budget",id:credit.id,key:dst.key,digest:"sha256:"+credit.digest,event:"budget.changed",phase:null,
    ...(g.branch===dest.branch?{}:{relatedScope:{branch:g.branch,rev:debit.at,generation:Number(source!.generation),subject:src.key}})};
}

function record(v:unknown):v is Record<string,unknown>{return !!v&&typeof v==="object"&&!Array.isArray(v);}
const opaque=(v:unknown):v is string=>typeof v==="string"&&/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/.test(v);
function fields(v:unknown,keys:string[]):v is Record<string,unknown>{
  return record(v)&&keys.length===Object.keys(v).length&&keys.every(k=>Object.hasOwn(v,k));
}
function unit(x:unknown):x is number{return typeof x==="number"&&Number.isSafeInteger(x)&&x>=0;}
export function validAmount(v:unknown):v is Amount{
  return fields(v,["money","tokens","wallTimeMs"])&&(v.tokens===null||unit(v.tokens))&&(v.wallTimeMs===null||unit(v.wallTimeMs))&&
    (v.money===null||(fields(v.money,["currency","minorUnits"])&&typeof v.money.currency==="string"&&/^[A-Z]{3}$/.test(v.money.currency)&&unit(v.money.minorUnits)))&&
    (v.money!==null||v.tokens!==null||v.wallTimeMs!==null);
}
function validTariff(value: unknown): value is Tariff {
  if (!record(value) || !unit(value.inputTokenMinorUnits) || !unit(value.outputTokenMinorUnits) ||
      Object.keys(value).some(key=>!["inputTokenMinorUnits","outputTokenMinorUnits","maxWallMs","modelRates"].includes(key)) ||
      (value.maxWallMs !== undefined && (!unit(value.maxWallMs) || value.maxWallMs===0))) return false;
  if (value.modelRates === undefined) return true;
  return record(value.modelRates) && Object.entries(value.modelRates).every(([id,rates]) =>
    /^t3\.[0-9a-f]{64}$/.test(id) && fields(rates,["inputTokenMinorUnits","outputTokenMinorUnits"]) &&
    unit(rates.inputTokenMinorUnits) && unit(rates.outputTokenMinorUnits));
}
// Only the authenticated installation-owner provisioning seam can establish
// an opening balance. The envelope identifier can be consumed exactly once.
export function* openOfficeBudget(sessionId:string,cmd:unknown):Program<unknown>{
  if(!fields(cmd,["op","scope","expected","requestId","authorizationRef","amount","tariff"])||cmd.op!=="control.fund"
    ||typeof cmd.requestId!=="string"||!/^[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i.test(cmd.requestId)||!fields(cmd.authorizationRef,["id","digest"])||!opaque(cmd.authorizationRef.id)
    ||typeof cmd.authorizationRef.digest!=="string"||!/^sha256:[a-f0-9]{64}$/.test(cmd.authorizationRef.digest)
    ||!fields(cmd.expected,["branchRevision","policyRevision","activationGeneration"])
    ||!fields(cmd.scope,["organizationId","branchId","rootId","extent"])||!opaque(cmd.scope.organizationId)||!opaque(cmd.scope.branchId)
    ||(cmd.scope.rootId!==null&&!opaque(cmd.scope.rootId))||cmd.scope.extent!=="subtree"
    ||!validAmount(cmd.amount)||!positive(cmd.amount)
    ||!validTariff(cmd.tariff))
    fail("INVALID_ARGUMENT","Invalid owner opening envelope.");
  const scope=cmd.scope as Scope;
  yield* rows("UPDATE sobol_control_authority SET policy=policy WHERE singleton=1");
  const actor=yield* identify({channel:"office",sessionId});
  if(!actor.owner)fail("FORBIDDEN","Opening funding requires installation owner.");
  yield* publishNative(scope.branchId);
  const [b]=yield* rows("SELECT b.*,a.policy FROM sobol_control_branches b CROSS JOIN sobol_control_authority a WHERE b.branch=? AND b.org=? AND b.creator=?",
    scope.branchId,scope.organizationId,actor.principal);
  if(!b)fail("FORBIDDEN","Scope is unavailable.");
  // New branches receive existing owner funds through budget.allocate only.
  const [origin]=yield* rows("SELECT base,imported FROM sobol_org_branches WHERE branch=?",scope.branchId);
  if(!origin||origin.base!==null||origin.imported!==null)fail("FORBIDDEN","A branch experiment requires allocation from an existing account.");
  const g=yield* historicalOrgGraph(scope.branchId);
  yield* authorize(actor,b,scope,"sobol:budget:allocate",g);
  const digest=hash(cmd);
  const [prior]=yield* rows("SELECT digest,receipt FROM sobol_control_opening WHERE authorization=? OR request=?",cmd.authorizationRef.id,cmd.requestId);
  if(prior){if(prior.digest!==digest)fail("IDEMPOTENCY_CONFLICT","The opening envelope or request was already used.");return JSON.parse(String(prior.receipt));}
  if((yield* rows("SELECT 1 FROM sobol_control_commits WHERE principal=? AND request=?",actor.principal,cmd.requestId)).length)
    fail("IDEMPOTENCY_CONFLICT","Request ID already names another intent.");
  if(cmd.expected.branchRevision!==g.at)fail("STALE_REVISION","Opening branch advanced.");
  if(cmd.expected.policyRevision!==b.policy)fail("POLICY_CHANGED","Opening policy advanced.");
  if(cmd.expected.activationGeneration!==b.generation)fail("GENERATION_CHANGED","Opening generation advanced.");
  const subject=keyOf(g,scope.rootId)??[...g.nodes.values()].find(e=>e.parent===null)?.key;
  if(!subject)fail("NOT_FOUND","Missing canonical scope root.");
  if(officeAccounts(g).some(a=>a.subject===subject))fail("INVALID_ARGUMENT","An opening account already exists for this subject.");
  const a:Account={key:randomUUID(),subject,source:null,revision:1,currency:cmd.amount.money?.currency??null,
    ...(cmd.authorizationRef.id==="office."+cmd.requestId ? {loopbackOnly:true as const} : {}),
    limit:cmd.amount,reserved:none(cmd.amount),spent:none(cmd.amount),inputRate:cmd.tariff.inputTokenMinorUnits,
    outputRate:cmd.tariff.outputTokenMinorUnits,branch:g.branch,
    ...(unit(cmd.tariff.maxWallMs) ? {maxWallMs:cmd.tariff.maxWallMs} : {}),
    ...(cmd.tariff.modelRates ? {modelRates:cmd.tariff.modelRates} : {})};
  const balance=yield* put(g,a);
  const operationId=randomUUID(),recordedAt=new Date().toISOString();
  const [pos]=yield* rows(`INSERT INTO sobol_control_commits
    (branch,rev,generation,policy,recorded,principal,request,operation_id,digest,operation,subject,event_type)
    VALUES(?,?,?,?,?,?,?,?,?,'control.fund',?,'budget.changed') RETURNING seq`,g.branch,balance.at,Number(b.generation),Number(b.policy),recordedAt,
    actor.principal,cmd.requestId,operationId,"sha256:"+digest,a.key);
  const commitSeq=Number(pos!.seq);
  const receipt={schemaVersion:"sobol.office-mcp.v1",operationId,requestId:cmd.requestId,intentDigest:"sha256:"+digest,status:"succeeded",
    commitSeq,branchRevision:balance.at,resultRef:{kind:"budget",id:balance.id,scope,commitSeq,branchRevision:balance.at,digest:"sha256:"+balance.digest},
    error:null,nextAction:null,phase:null,audit:{actorRef:actor.principal,channel:"maintenance",causationRequestId:cmd.requestId,
    operation:null,expected:cmd.expected,actual:cmd.expected,recordedAt}};
  yield* rows("UPDATE sobol_control_commits SET receipt=? WHERE seq=?",JSON.stringify(receipt),commitSeq);
  yield* rows("DELETE FROM sobol_control_pending WHERE branch=?",g.branch);
  const result={scope,requestId:cmd.requestId,budgetId:balance.id,budgetRevision:a.revision,branchRevision:balance.at,
    policyRevision:Number(b.policy),activationGeneration:Number(b.generation),commitSeq:Number(pos!.seq),authorizationRef:cmd.authorizationRef};
  yield* rows("INSERT INTO sobol_control_opening VALUES(?,?,?,?,?,?)",cmd.authorizationRef.id,digest,actor.principal,g.branch,cmd.requestId,JSON.stringify(result));
  return result;
}
export function dispatchAccount(g: Graph, key: string, wallets = officeAccounts(g)): Account {
  return walletLookup(wallets)(g, key) ?? fail("INSUFFICIENT_BUDGET", "Work order has no active scoped budget.");
}

export function dispatchHold(available: Amount, inputRate: number, outputRate: number, ceiling: DispatchCeiling): Amount {
  const tokens = ceiling.inputTokens + ceiling.outputTokens;
  const cost = ceiling.inputTokens * inputRate + ceiling.outputTokens * outputRate;
  if (![inputRate, outputRate, ceiling.inputTokens, ceiling.outputTokens, ceiling.wallTimeMs, tokens, cost].every(unit) ||
      ceiling.outputTokens === 0 || ceiling.wallTimeMs === 0) {
    fail("INVALID_ARGUMENT", "Invalid physical resource ceiling.");
  }
  const hold = {
    tokens: available.tokens === null ? null : tokens,
    money: available.money ? { currency: available.money.currency, minorUnits: cost } : null,
    wallTimeMs: available.wallTimeMs === null ? null : ceiling.wallTimeMs,
  };
  calc(available, hold, -1);
  return hold;
}

export function* chargeOfficeAttempt(workOrderId:string,attempt:string,action:"reserve"|"settle",inputTokens=0,outputTokens=0,ceiling?:DispatchCeiling,modelId?:string):Program<void>{
  if(!workOrderId.startsWith("s5."))return;
  const [installed]=yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_managed'");
  if(!installed)return;
  const [,namespace64,key64,...extra]=workOrderId.split(".");
  if(!namespace64||!key64||extra.length)fail("BINDING_STALE","Invalid native order reference.");
  const ns=Buffer.from(namespace64,"base64url").toString("hex"),key=Buffer.from(key64,"base64url").toString("utf8");
  if(ns.length!==32||instanceId(ns,key)!==workOrderId)fail("BINDING_STALE","Malformed work-order identity.");
  const [managed]=yield* rows("SELECT m.branch FROM sobol_org_branches b JOIN sobol_control_managed m ON m.branch=b.branch WHERE b.namespace=?",ns);
  if(!managed)return;
  const g=yield* historicalOrgGraph(String(managed.branch));
  if(g.nodes.get(key)?.kind!=="order")fail("BINDING_STALE","Work order is unavailable.");
  const [charge]=yield* rows("SELECT * FROM sobol_control_charges WHERE attempt=?",attempt);
  let a:Account|undefined,observed:Amount;
  const wallets=officeAccounts(g);
  if(action==="reserve"){
    if(charge)fail("IDEMPOTENCY_CONFLICT","Physical attempt already reserved.");
    a=dispatchAccount(g,key,wallets);
    const available=free(a);
    // Historical engineering bindings can lack a per-call price ceiling.
    const price=(modelId && a.modelRates?.[modelId]) || {inputTokenMinorUnits:a.inputRate,outputTokenMinorUnits:a.outputRate};
    const hold=ceiling ? dispatchHold(available,price.inputTokenMinorUnits,price.outputTokenMinorUnits,ceiling) : available;
    observed=hold;
    if(!ceiling && dimensions.some(k=>numbers(hold)[k]===0))fail("INSUFFICIENT_BUDGET","A resource dimension is exhausted.");
    a.reserved=calc(a.reserved,hold,1);
    yield* rows("INSERT INTO sobol_control_charges(attempt,branch,account,hold,started) VALUES(?,?,?,?,?)",attempt,g.branch,a.key,JSON.stringify(hold),Date.now());
    if (modelId) yield* rows("INSERT INTO sobol_control_native_prices(attempt,model_id,input_rate,output_rate) VALUES(?,?,?,?)",
      attempt,modelId,price.inputTokenMinorUnits,price.outputTokenMinorUnits);
  }else{
    if(!charge||charge.branch!==g.branch)fail("OUTCOME_UNKNOWN","No matching budget reservation.");
    const usage=canonical([inputTokens,outputTokens]);
    if(charge.settlement){if(charge.settlement!==usage)fail("OUTCOME_UNKNOWN","Settlement conflicts with prior usage.");return;}
    a=wallets.find(w=>w.key===charge.account);
    if(!a)fail("OUTCOME_UNKNOWN","Reservation account is unavailable.");
    const hold=JSON.parse(String(charge.hold)) as Amount;
    const wall=Date.now()-Number(charge.started),usedTokens=inputTokens+outputTokens;
    const [priceTable]=yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_prices'");
    const [price]=priceTable ? yield* rows("SELECT input_rate,output_rate FROM sobol_control_native_prices WHERE attempt=?",attempt) : [];
    // Before tariff snapshots existed every attempt used the account's default rates.
    const cost=inputTokens*Number(price?.input_rate??a.inputRate)+outputTokens*Number(price?.output_rate??a.outputRate);
    if(!unit(inputTokens)||!unit(outputTokens)||!unit(usedTokens)||!unit(cost)||!unit(wall))fail("OUTCOME_UNKNOWN","Observed usage is ambiguous.");
    const used:Amount={money:hold.money?{currency:hold.money.currency,minorUnits:cost}:null,
      tokens:hold.tokens===null?null:usedTokens,wallTimeMs:hold.wallTimeMs===null?null:wall};
    observed=used;
    calc(hold,used,-1);
    a.reserved=calc(a.reserved,hold,-1);a.spent=calc(a.spent,used,1);
    yield* rows("UPDATE sobol_control_charges SET settlement=? WHERE attempt=?",usage,attempt);
  }
  a.revision++;
  const saved=yield* put(g,a);
  const [journal]=yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_charge_evidence'");
  if(journal){
    const path:{key:string;kind:string}[]=[];
    let node=g.nodes.get(key);
    while(node){
      const module=node.kind==="organization"&&node.parent!==null;
      path.push({key:node.key,kind:module?"module":node.kind});
      node=node.parent===null?undefined:g.nodes.get(node.parent);
    }
    yield* rows("INSERT INTO sobol_control_charge_evidence(branch,rev,attempt,action,account,work,path,amount) VALUES(?,?,?,?,?,?,?,?)",
      g.branch,saved.at,attempt,action,a.key,key,JSON.stringify(path),JSON.stringify(observed));
  }
}
