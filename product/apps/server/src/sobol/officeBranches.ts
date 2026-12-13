import { requireOfficeHostQuiescence } from "./officeHostAuthority.ts";
import { randomUUID } from "node:crypto";
import { parseSobolInput } from "@t3tools/contracts/sobol-office";
import { checkRestoreObjects } from "./orgRestoreObjects.ts";
import type { SobolInput, SobolOutput } from "@t3tools/contracts/sobol-office";
import { historicalOrgGraph, instanceId, orgProgram, retainHistoricalOfficePoint, type Graph, type OrgRow } from "./orgTime.ts";
import { OfficeFault, identify, authorize, contains, fail, hash, keyOf, rows, type Actor, type Program, type Scope, type OfficeCaller } from "./officeAuthority.ts";

type Descriptor = Extract<SobolOutput<"checkpoints.list">, {data: unknown}>["data"]["items"][number];
type BranchSummary = Extract<SobolOutput<"branches.list">, {data: unknown}>["data"]["items"][number];
type SourceCut = Descriptor["readPoint"];
type ForkInput = SobolInput<"branch.fork">;
type PointInput = SobolInput<"checkpoint.create">;

export function* graphAtCut(scope: Scope, source: PointInput["args"]["fromReadPoint"], live: Graph) {
  if (source.branchId !== scope.branchId) fail("READ_POINT_MISMATCH", "The cut belongs to another branch.");
  const [global] = yield* rows("SELECT COALESCE(MAX(seq),0) AS head FROM sobol_control_commits");
  const head = Number(global!.head);
  if (source.commitSeq > head) fail("HISTORY_UNAVAILABLE", "The cut has not been published.");
  const [point] = yield* rows("SELECT rev FROM sobol_control_commit_scopes WHERE branch=? AND seq<=? ORDER BY seq DESC LIMIT 1",
    scope.branchId, source.commitSeq);
  if (!point) fail("HISTORY_UNAVAILABLE", "No retained branch state exists at this cut.");
  const revision = Number(point.rev);
  const positioned: SourceCut = {branchId:scope.branchId, branchRevision:revision, commitSeq:source.commitSeq};
  return {graph: revision === live.at ? live : yield* historicalOrgGraph(scope.branchId, revision), positioned, head};
}

export function* visibleBranches(actor: Actor, scope: Scope, current: OrgRow, cut: number, filter: unknown, livePolicy: number | null) {
  const candidates = yield* rows(`SELECT b.*, l.parent_branch, l.continuation, p.descriptor,
      v.rev AS cut_rev, v.generation AS cut_generation, c.policy AS cut_policy
    FROM sobol_control_branches b
    JOIN sobol_control_commit_scopes v ON v.branch=b.branch
      AND v.seq=(SELECT MAX(z.seq) FROM sobol_control_commit_scopes z WHERE z.branch=b.branch AND z.seq<=?)
    JOIN sobol_control_commits c USING(seq)
    LEFT JOIN sobol_control_lineage l ON l.branch=b.branch
    LEFT JOIN sobol_control_points p ON p.id=l.checkpoint_id
    WHERE b.org=? ORDER BY b.branch`, cut, scope.organizationId);
  const result: BranchSummary[] = [];
  for (const candidate of candidates) {
    if (scope.rootId !== null && candidate.branch !== current.branch) continue;
    const branchId = String(candidate.branch);
    const graph = yield* historicalOrgGraph(branchId, Number(candidate.cut_rev));
    // The requesting scope is checked even when the branch names belong to one owner.
    if (candidate.branch !== current.branch) {
      const target: Scope = {...scope, branchId, rootId:null, extent:"subtree"};
      try {
        yield* authorize(actor, candidate, target, "sobol:history:read", yield* historicalOrgGraph(branchId));
      } catch (error) {
        if (error instanceof OfficeFault && error.code === "FORBIDDEN") continue;
        throw error;
      }
    }
    let source = candidate.descriptor ? JSON.parse(String(candidate.descriptor)) as Descriptor : null;
    if (source) {
      const [parent] = yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=?",
        source.scope.branchId, scope.organizationId);
      if (!parent) fail("HISTORY_UNAVAILABLE","The branch lineage has no retained parent.");
      try {
        yield* authorize(actor,parent,source.scope,"sobol:history:read",yield* historicalOrgGraph(source.scope.branchId));
        yield* authorize(actor,parent,source.scope,"sobol:history:read",
          yield* historicalOrgGraph(source.scope.branchId,source.readPoint.branchRevision));
      } catch(error) {
        if (!(error instanceof OfficeFault && ["FORBIDDEN","NOT_FOUND"].includes(error.code))) throw error;
        source=null;
      }
    }
    if (filter !== undefined && (!source || source.scope.branchId !== filter)) continue;
    // A resumed branch may be idle while waiting for an independent decision.
    // Use the last released organization scope at this cut, never a later job.
    const paused=[...graph.fences.values()].some(f=>f.root===null);
    const [last]=paused?[]:yield* rows(`SELECT event_type FROM sobol_control_commits
      WHERE branch=? AND seq<=? AND subject IS NULL AND event_type IN ('scope.paused','scope.resumed')
      ORDER BY seq DESC LIMIT 1`,branchId,cut);
    result.push({
      id: branchId, name:String(candidate.name), organizationId:scope.organizationId,
      parentBranchId:source?.scope.branchId ?? null,
      sourceCheckpoint:source ? {id:source.id, digest:source.digest} : null,
      sourceReadPoint:source?.readPoint ?? null, continuation:source ? candidate.continuation as BranchSummary["continuation"] : null,
      executionState:paused?"paused":last?.event_type==="scope.resumed"?"running":"unavailable",
      activationGeneration:Number(candidate.cut_generation), policyRevision:livePolicy ?? Number(candidate.cut_policy),
    });
  }
  return result;
}

// The verifier passes these roots from the host's immutable Git store.
// This set is never decoded from a public request.
type GitRef = {kind:string; oid:string};
type FrozenEntity = {text?:string;origin?:string;key:string; kind:string; state?:string; parent:string|null; refs:GitRef[]};
const refKey = (ref:GitRef) => ref.kind + "/" + ref.oid;

// A prior publication witnesses a single cut. A matching branch revision alone
// cannot establish the state of native sessions or effects at another time.
function* retainedOfficeSnapshot(scope:Scope,root:string|null,positioned:SourceCut){
  const [entry]=yield* rows(`SELECT p.* FROM sobol_control_points p
    JOIN sobol_control_commits c ON p.publication_id=c.operation_id AND c.branch=p.branch
    WHERE p.branch=? AND p.root IS ? AND p.extent=? AND p.source_seq=? AND p.source_rev=?
      AND c.operation='checkpoint.create' AND c.event_type='checkpoint.created'
      AND json_extract(c.receipt,'$.resultRef.id')=p.id AND json_extract(c.receipt,'$.resultRef.digest')=p.digest
      AND c.seq>p.source_seq ORDER BY c.seq LIMIT 1`,
    scope.branchId,root,scope.extent,positioned.commitSeq,positioned.branchRevision);
  if(!entry)return;
  const descriptor=JSON.parse(String(entry.descriptor)) as Descriptor;
  const nativeDigest=String(entry.native_digest);
  const expected="sha256:"+hash({nativeDigest,scope,positioned,closure:descriptor.closure,
    label:entry.label,continuation:"portable"});
  if(descriptor.id!==entry.id || descriptor.digest!==expected || entry.digest!==expected ||
      hash(descriptor.scope)!==hash(scope) || hash(descriptor.readPoint)!==hash(positioned) ||
      descriptor.completeness!=="complete" || !descriptor.continuations.includes("portable"))
    fail("CHECKPOINT_INCOMPLETE","The retained checkpoint does not match the requested historical position.");
  // Export replays the immutable stream and authenticates the snapshot digest.
  const snapshot=yield* orgProgram({op:"export",checkpoint:nativeDigest});
  if(snapshot.source!==scope.branchId || snapshot.at!==positioned.branchRevision ||
      snapshot.root!==root || snapshot.scope!==scope.extent || snapshot.digest!==nativeDigest)
    fail("CHECKPOINT_INCOMPLETE","The retained snapshot has a different scope.");
  return snapshot;
}

export function* checkpointRoots(actor:Actor, scope:Scope, request:PointInput, branch:OrgRow, live:Graph) {
  const {graph,positioned,head} = yield* graphAtCut(scope, request.args.fromReadPoint, live);
  yield* authorize(actor, branch, scope, "sobol:checkpoint:create", graph);
  const root = keyOf(graph,scope.rootId);
  const refs = new Map<string,GitRef>();
  const witness=positioned.commitSeq===head?undefined:yield* retainedOfficeSnapshot(scope,root,positioned);
  if(witness){
    for(const entity of witness.entities as FrozenEntity[])for(const ref of entity.refs)refs.set(refKey(ref),ref);
    return [...refs.values()];
  }
  for (const entity of graph.nodes.values()) {
    if (!contains(graph,root,entity.key) || (scope.extent==="self" && root!==entity.key)) continue;
    for (const ref of entity.refs) refs.set(refKey(ref), ref);
  }
  return [...refs.values()];
}

// A whole-host archive may preserve a witnessed, uncertain invocation for
// reconciliation. It is never a grant to repeat it or fork the operation.
function retainedInvocation(entity:FrozenEntity,namespace:string,entities:FrozenEntity[]) {
  if(entity.state!=="unknown" || !entity.parent || !entity.text ||
      !entities.some(e=>e.key===entity.parent && e.kind==="order"))return false;
  try {
    const data=JSON.parse(entity.text);
    return data.format==="sobol.native-tool-effect.v1" &&
      data.workOrderId===instanceId(namespace,entity.parent) &&
      entity.origin===instanceId(namespace,entity.key) &&
      [data.threadId,data.runId,data.attemptId,data.operationId,data.providerThreadId,data.turnItemId]
        .every(value=>typeof value==="string" && value.length>0) &&
      Number.isSafeInteger(data.generation) && data.generation>0 &&
      /^sha256:[0-9a-f]{64}$/.test(data.actionDigest) &&
      entity.key==="n."+hash(["external",namespace,entity.parent,data.attemptId,data.turnItemId]).slice(0,38);
  }catch{return false;}
}

export function requirePortable(entities: FrozenEntity[], verified: ReadonlySet<string>,archiveNamespace?:string) {
  let unresolved=false;
  for (const entity of entities) {
    if (entity.refs.some(ref => !verified.has(refKey(ref)))) {
      fail("ASSET_CLOSURE_INCOMPLETE", "A referenced Git object has no verified content closure.");
    }
    if (entity.kind === "effect" && !["settled","cancelled","historical"].includes(entity.state ?? "")) {
      if(!archiveNamespace || !retainedInvocation(entity,archiveNamespace,entities))
        fail("EXTERNAL_EFFECT_UNRESOLVED", "Reconcile the external outcome before a continuation.");
      unresolved=true;
    }
    if (entity.kind === "workspace" && (entity.state === "unsealed" ||
        entity.refs.filter(ref => ref.kind === "workspace-tree").length !== 1)) {
      fail("CHECKPOINT_INCOMPLETE", "The workspace has no sealed tree at this cut.");
    }
    if (entity.kind === "session" && (entity.state === "unavailable" || !entity.refs.length)) {
      fail("CHECKPOINT_INCOMPLETE", "The retained session has no portable context at this cut.");
    }
    if (entity.kind === "artifact" && entity.state === "input" && !entity.refs.length) {
      fail("CHECKPOINT_INCOMPLETE", "The input digest has no retained artifact bytes.");
    }
  }
  return unresolved;
}

export function* createOfficePoint(actor:Actor, request:PointInput, branch:OrgRow, live:Graph,
    operationId:string, recordedAt:string, verified:ReadonlySet<string>) {
  const {scope,args} = request;
  const {graph,positioned,head} = yield* graphAtCut(scope,args.fromReadPoint,live);
  yield* authorize(actor,branch,scope,"sobol:checkpoint:create",graph);
  if (args.continuation === "native") {
    fail("NATIVE_FORK_UNAVAILABLE", "This installation has no verified native-session fork adapter.");
  }
  const root = keyOf(graph,scope.rootId);
  // Existing orgProgram sampling is valid only at the current cut. A past cut
  // retains only the facts already published in that revision of the stream.
  const witness=positioned.commitSeq===head?undefined:yield* retainedOfficeSnapshot(scope,root,positioned);
  const point = witness ? {checkpoint:witness.digest,nativeCoverage:witness.nativeCoverage}
    : positioned.commitSeq === head
    ? yield* orgProgram({op:"checkpoint",branch:scope.branchId,root,scope:scope.extent,
        expected:live.at,request:"office.checkpoint."+operationId})
    : yield* retainHistoricalOfficePoint(graph,root,scope.extent);
  const nativeDigest = String(point.checkpoint);
  const snapshot = witness ?? (yield* orgProgram({op:"export",checkpoint:nativeDigest}));
  const entities = snapshot.entities as FrozenEntity[];
  if (scope.extent === "self" && entities.some(entity => entity.key !== root)) {
    fail("SCOPE_MISMATCH","This point includes dependent entities. Select the explicit subtree.");
  }
  if (!witness && positioned.commitSeq !== head && entities.some(e => ["session","lease","workspace","effect"].includes(e.kind))) {
    fail("CHECKPOINT_INCOMPLETE","This historical cut has no witnessed quiet runtime and workspace boundary.");
  }
  const wholeHost=root===null && scope.extent==="subtree" && positioned.commitSeq===head;
  const unresolved=requirePortable(entities,verified,wholeHost?graph.namespace:undefined);
  if(unresolved)yield* requireOfficeHostQuiescence(graph);
  const id = randomUUID();
  const closure:Descriptor["closure"] = {domain:"complete",context:"complete",workspace:"complete",
    assets:"complete",runtime:point.nativeCoverage==="observed"?"partial":"unavailable",externalEffects:unresolved?"unresolved":"reconciled"};
  const digest = "sha256:"+hash({nativeDigest,scope,positioned,closure,label:args.label,continuation:args.continuation});
  const descriptor:Descriptor = {id,digest,scope,readPoint:positioned,createdAt:recordedAt,
    continuations:["portable"],completeness:"complete",closure,blockingReasons:unresolved?["EXTERNAL_EFFECT_UNRESOLVED"]:[]};
  yield* rows(`INSERT INTO sobol_control_points(id,branch,root,extent,source_seq,source_rev,native_digest,digest,label,descriptor,publication_id)
    VALUES(?,?,?,?,?,?,?,?,?,?,?)`, id,scope.branchId,root,scope.extent,positioned.commitSeq,positioned.branchRevision,
    nativeDigest,digest,args.label,JSON.stringify(descriptor),operationId);
  return {scope,rev:live.at,kind:"checkpoint",id,key:root,digest,event:"checkpoint.created",phase:null};
}

export function* forkOfficePoint(actor:Actor, request:ForkInput, branch:OrgRow, live:Graph, operationId:string, verified:ReadonlySet<string>) {
  const {scope,args} = request;
  const [entry] = yield* rows("SELECT * FROM sobol_control_points WHERE branch=? AND id=? AND digest=?",
    scope.branchId,args.checkpointRef.id,args.checkpointRef.digest);
  if (!entry) fail("NOT_FOUND","No immutable checkpoint matches this branch, ID and digest.");
  const descriptor = JSON.parse(String(entry.descriptor)) as Descriptor;
  const past = yield* historicalOrgGraph(scope.branchId,descriptor.readPoint.branchRevision);
  const root = keyOf(past,scope.rootId);
  const selected = entry.root === null ? null : String(entry.root);
  if (!contains(past,root,selected) || (scope.extent==="self" && (root!==selected || entry.extent!=="self"))) {
    fail("SCOPE_MISMATCH","The requested checkpoint extends beyond the command scope.");
  }
  yield* authorize(actor,branch,descriptor.scope,"sobol:branch:fork",past);
  yield* authorize(actor,branch,descriptor.scope,"sobol:branch:fork",live);
  if (!descriptor.continuations.includes(args.continuation)) {
    fail(args.continuation==="native"?"NATIVE_FORK_UNAVAILABLE":"CHECKPOINT_INCOMPLETE",
      "The selected checkpoint does not support that continuation.");
  }
  const snapshot = yield* orgProgram({op:"export",checkpoint:String(entry.native_digest)});
  requirePortable(snapshot.entities as FrozenEntity[],verified);
  const childId = randomUUID();
  yield* orgProgram({op:"fork",branch:childId,checkpoint:String(entry.native_digest),request:"office.fork."+operationId});
  const pause = yield* orgProgram({op:"pause",branch:childId,root:null,scope:"subtree",expected:0,
    request:"office.fence."+operationId});
  const child = yield* historicalOrgGraph(childId);
  const advisor = branch.advisor && child.nodes.has(String(branch.advisor)) ? String(branch.advisor) : null;
  yield* rows("INSERT INTO sobol_control_branches(branch,org,name,creator,advisor) VALUES(?,?,?,?,?)",
    childId,scope.organizationId,args.name,String(branch.creator),advisor);
  yield* rows("INSERT INTO sobol_control_lineage(branch,parent_branch,checkpoint_id,continuation,publication_id) VALUES(?,?,?,?,?)",
    childId,scope.branchId,descriptor.id,args.continuation,operationId);
  const target:Scope={organizationId:scope.organizationId,branchId:childId,rootId:null,extent:"subtree"};
  return {scope:target,rev:Number(pause.at),kind:"branch",id:childId,key:null,digest:descriptor.digest,
    event:"branch.created",phase:"paused" as const,
    relatedScope:{branch:scope.branchId,rev:live.at,generation:Number(branch.generation),subject:selected}};
}

export function* visiblePoints(scope:Scope, graph:Graph, cut:number, args:Record<string,unknown>) {
  const root = keyOf(graph,scope.rootId);
  const points = yield* rows(`SELECT p.descriptor,p.root FROM sobol_control_points p
    JOIN sobol_control_commits c ON c.operation_id=p.publication_id
    WHERE p.branch=? AND c.seq<=? ORDER BY c.seq DESC,p.id`,scope.branchId,cut);
  const visible:Descriptor[]=[];
  for (const entry of points) {
    const subject = entry.root === null ? null : String(entry.root);
    if (scope.extent==="self" ? subject!==root : !contains(graph,root,subject)) continue;
    const point = JSON.parse(String(entry.descriptor)) as Descriptor;
    if (scope.extent==="self" && point.scope.extent!=="self") continue;
    if (args.completeness && args.completeness!==point.completeness) continue;
    if (args.continuation && !point.continuations.some(c=>c===args.continuation)) continue;
    visible.push(point);
  }
  return visible;
}

// Recheck grants and CAS during the subsequent writer transaction. This first
// read takes a fixed immutable set of Git roots out of the SQLite writer lock.
export function* officeClosurePlan(caller: OfficeCaller, op:"checkpoint.create"|"branch.fork", input:unknown):Program<GitRef[]> {
  const req = parseSobolInput(op,input) as PointInput|ForkInput;
  const actor = yield* identify(caller);
  const [branch] = yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=?",req.scope.branchId,req.scope.organizationId);
  if (!branch) fail("FORBIDDEN","Scope is unavailable.");
  const live = yield* historicalOrgGraph(req.scope.branchId);
  yield* authorize(actor,branch,req.scope,op==="checkpoint.create"?"sobol:checkpoint:create":"sobol:branch:fork",live);
  const [prior] = yield* rows("SELECT 1 AS found FROM sobol_control_commits WHERE principal=? AND request=?",actor.principal,req.requestId);
  if (prior) return [];
  if (op==="checkpoint.create") return yield* checkpointRoots(actor,req.scope,req as PointInput,branch,live);
  const ref = (req as ForkInput).args.checkpointRef;
  const [point] = yield* rows("SELECT native_digest,descriptor FROM sobol_control_points WHERE id=? AND digest=? AND branch=?",
    ref.id,ref.digest,req.scope.branchId);
  if (!point) return [];
  const descriptor = JSON.parse(String(point.descriptor)) as Descriptor;
  const past = yield* historicalOrgGraph(req.scope.branchId, descriptor.readPoint.branchRevision);
  const root = keyOf(past,req.scope.rootId), selected = keyOf(past,descriptor.scope.rootId);
  if (!contains(past,root,selected) || (req.scope.extent==="self" && (root!==selected || descriptor.scope.extent!=="self"))) return [];
  yield* authorize(actor,branch,descriptor.scope,"sobol:branch:fork",live);
  yield* authorize(actor,branch,descriptor.scope,"sobol:branch:fork",past);
  const frozen = yield* orgProgram({op:"export",checkpoint:String(point.native_digest)});
  return (frozen.entities as FrozenEntity[]).flatMap(entity=>entity.refs);
}

export async function verifyOfficeRoots(refs:GitRef[]):Promise<ReadonlySet<string>> {
  if (refs.length===0) return new Set();
  try {
    await checkRestoreObjects({op:"put",entity:{refs}});
    return new Set(refs.map(refKey));
  } catch {
    // The writer reports ASSET_CLOSURE_INCOMPLETE in its typed durable receipt.
    return new Set();
  }
}
