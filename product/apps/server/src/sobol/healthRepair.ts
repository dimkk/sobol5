// One qualified maintenance operation. Its command and paths are not supplied by a worker.
import type { DatabaseSync } from "node:sqlite";
import { canonical, instanceId } from "./orgTime.ts";
import { createHash } from "node:crypto";
import { isRecord } from "./intent.ts";
import { fact, type ReviewFact } from "./reviewProof.ts";
import type { OrgQuery, OrgRow } from "./orgTime.ts";

const checksumProgram = [
  'const fs=require("node:fs"),h=require("node:crypto"),c=fs.constants;',
  'const fd=fs.openSync("payload.bin",c.O_RDONLY|c.O_NOFOLLOW|c.O_NONBLOCK);',
  'const s=fs.fstatSync(fd);if(!s.isFile()||s.nlink!==1||s.size>1048576)throw Error("invalid payload");',
  'const b=Buffer.alloc(s.size);if(fs.readSync(fd,b,0,b.length,0)!==s.size)throw Error("unstable payload");',
  'fs.closeSync(fd);const name=fs.mkdtempSync(".sobol-checksum-"),out=name+"/value";',
  'try{fs.writeFileSync(out,h.createHash("sha256").update(b).digest("hex")+"\\n",{flag:"wx",mode:384});',
  'fs.renameSync(out,"payload.sha256")}finally{fs.rmSync(name,{recursive:true,force:true})}',
].join("");
export const checksumRepairCommand = "node -e '" + checksumProgram + "'";
export const checksumRepairAction = createHash("sha256").update(JSON.stringify(["shell",checksumRepairCommand])).digest("hex");

type Program<T> = Generator<OrgQuery,T,OrgRow[]>;
type Repair = { branch:string; orderId:string; parentId:string; health:string; proof:string;
  inputOid:string; criteriaOid:string; protectedSha256:string; payloadSha256:string };
type Entity = { key:string; id:string; parent:string|null; kind:string; state?:string;
  text?:string; refs?:{ kind:string; oid:string }[]; links?:{ rel:string; to:string }[] };

function requireRepair<T>(value:T): asserts value {
  if (!value) throw Error("unqualified_health_repair");
}
function healthEvidence(x:unknown) {
  requireRepair(isRecord(x) && Object.keys(x).length === 4 && x.format === "sobol.workspace-checksum-health.v1"
    && typeof x.protectedSha256 === "string" && /^[0-9a-f]{64}$/.test(x.protectedSha256)
    && typeof x.payloadSha256 === "string" && /^[0-9a-f]{64}$/.test(x.payloadSha256)
    && (x.observedSha256 === null || (typeof x.observedSha256 === "string" && /^[0-9a-f]{64}$/.test(x.observedSha256))));
  return { payload:x.payloadSha256, protected:x.protectedSha256, observed:x.observedSha256 };
}
function hasRef(entity:Entity|undefined,kind:string,oid:string) {
  const selected=entity?.refs?.filter(r=>r.kind===kind);
  return selected?.length===1 && selected[0]?.oid===oid;
}

export function* enrolledRepair(id:string):Program<Repair|undefined> {
  const [row] = yield {sql:"SELECT json_extract(reply,'$.repair') AS repair FROM sobol_delegation_receipts WHERE json_extract(reply,'$.repair.orderId')=? LIMIT 1",params:[id]};
  return row ? JSON.parse(String(row.repair)) as Repair : undefined;
}

export function* healthScope(branch:string,parent:Entity,child:Entity,key:string,members:Entity[]):Program<Repair> {
  const [guard]=yield {sql:"SELECT 1 FROM sqlite_schema WHERE type='trigger' AND name='sobol_health_repair_tool_once'",params:[]};
  requireRepair(guard);
  const [latest]=yield {sql:`SELECT payload_json,metadata_json FROM orchestration_events
    WHERE aggregate_kind='sobol' AND event_type='sobol.review.recorded' AND correlation_id=? ORDER BY sequence DESC LIMIT 1`,params:[parent.id]};
  requireRepair(latest);
  const {cmd,proof}=fact(JSON.parse(String(latest.payload_json)).record);
  const evidence=healthEvidence(proof.evidence);
  const observed=members.find(e=>e.key===key);
  const index=new Map(members.map(e=>[e.key,e]));
  function subject(key:string,kind:string,ref:string,oid:string) {
    let item=index.get(key);
    if(item?.kind!==kind || !hasRef(item,ref,oid)) return false;
    for(let depth=0;item && depth<=index.size;depth++) {
      if(item.kind==="order") return item.id===parent.id;
      item=item.parent===null?undefined:index.get(item.parent);
    }
    return false;
  }
  const [plan]=yield {sql:`SELECT p.current_revision,v.digest FROM sobol_plan_profiles p JOIN sobol_plan_versions v
    ON p.work_order_id=v.work_order_id AND p.generation=v.generation AND p.current_revision=v.revision
    WHERE p.work_order_id=? AND p.generation=?`,params:[parent.id,cmd.generation]};
  requireRepair(plan?.current_revision===cmd.expectedPlanRevision && plan?.digest===proof.plan);
  requireRepair(cmd.branch===branch && cmd.order===parent.key && cmd.key===key && proof.workOrderId===parent.id &&
    proof.decision==="repair" && evidence.payload!==evidence.observed &&
    JSON.parse(String(latest.metadata_json)).principal===proof.principal &&
    observed?.kind==="decision" && observed.state==="repair" && observed.parent===parent.key &&
    observed.text==="sha256:"+proof.proof && hasRef(observed,"evidence",cmd.receiptOid) &&
    observed.links?.some(l=>l.rel==="result" && l.to===cmd.result) &&
    observed.links?.some(l=>l.rel==="criteria" && l.to===cmd.criteria) &&
    hasRef(parent,"input",cmd.inputOid) && subject(cmd.result,"artifact","artifact",cmd.artifactOid) &&
    subject(cmd.criteria,"criteria","criteria",cmd.criteriaOid) && hasRef(child,"input",cmd.artifactOid));
  const [prior]=yield {sql:"SELECT 1 FROM sobol_delegation_receipts WHERE json_extract(reply,'$.repair.proof')=? LIMIT 1",params:[proof.proof]};
  requireRepair(!prior);
  return {branch,orderId:child.id,parentId:parent.id,health:key,proof:proof.proof,
    inputOid:cmd.artifactOid,criteriaOid:cmd.criteriaOid,protectedSha256:evidence.protected,payloadSha256:evidence.payload};
}

export function* verifyRepairResult(record:ReviewFact):Program<void> {
  // Review fixtures and databases from before the delegation migration can still accept ordinary reviews.
  const [table]=yield {sql:"SELECT 1 FROM sqlite_schema WHERE type='table' AND name='sobol_delegation_receipts'",params:[]};
  if (!table) return;
  const repair=yield* enrolledRepair(record.workOrderId);
  if (repair) checkResult(record,repair);
}
function checkResult(record:ReviewFact,repair:Repair){
  const {cmd,proof}=fact(record);
  requireRepair(cmd.branch===repair.branch && cmd.inputOid===repair.inputOid && cmd.criteriaOid===repair.criteriaOid);
  if (proof.decision==="accepted") {
    const evidence=healthEvidence(proof.evidence);
    requireRepair(evidence.protected===repair.protectedSha256 && evidence.payload===repair.payloadSha256 && evidence.observed===evidence.payload);
  }
}

// Rejoin the immutable enrollment with its exact source, grant and ACK before trusting
// a recovered live DB. An imported organizational branch has only historical facts.
export function verifyRepairEnrollments(db:DatabaseSync) {
  const table=(name:string)=>!!db.prepare("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?").get(name);
  const markerRows=table("sobol_org_versions")?db.prepare(`SELECT e.branch,e.rev,e.subject,e.value,v.body,
    b.namespace FROM sobol_org_events e JOIN sobol_org_versions v ON e.kind='put' AND e.value=v.digest
    JOIN sobol_org_branches b ON b.branch=e.branch WHERE e.subject GLOB 'd.*' AND
    json_extract(v.body,'$.kind')='obligation' AND json_extract(v.body,'$.state')='enrolled'`).all():[];
  const markers=new Map<string,{key:string; rev:number; expires:number; repair:Repair}>();
  for(const row of markerRows) {
    const entity=JSON.parse(String(row.body)), details=JSON.parse(entity.text);
    if(details.op!=="delegation.repair") continue;
    const rp=details.repair as Repair;
    requireRepair(rp && entity.origin===instanceId(String(row.namespace),entity.key) &&
      rp.branch===row.branch && rp.orderId===instanceId(String(row.namespace),entity.parent) &&
      shaString(canonical(entity))===row.value && !markers.has(rp.orderId));
    requireRepair(details.units===1 && canonical(details.actions)===canonical([checksumRepairAction]) &&
      Number.isSafeInteger(details.expiresAt) && entity.links.length===1 &&
      rp.parentId===instanceId(String(row.namespace),entity.links[0].to));
    markers.set(rp.orderId,{key:entity.key,rev:Number(row.rev),expires:details.expiresAt,repair:rp});
  }
  const receipts=table("sobol_delegation_receipts")?db.prepare(
    "SELECT reply FROM sobol_delegation_receipts WHERE json_type(reply,'$.repair') IS NOT NULL").all():[];
  requireRepair(receipts.length===markers.size);
  const consumed=new Set<string>();
  for(const row of receipts) {
    const reply=JSON.parse(String(row.reply)),rp=reply.repair as Repair,marker=markers.get(rp.orderId);
    requireRepair(marker && canonical(marker.repair)===canonical(rp) && reply.orderId===rp.orderId &&
      reply.branch===rp.branch && reply.at===marker.rev && canonical(reply.events)===canonical([marker.key]));
    markers.delete(rp.orderId);
    requireRepair(!consumed.has(rp.proof)); consumed.add(rp.proof);
    const grant=db.prepare("SELECT * FROM sobol_delegation_grants WHERE work_order=?").get(rp.orderId);
    requireRepair(grant?.parent_order===rp.parentId && grant.expires_at===marker.expires && grant.units===1 && grant.actions===canonical([checksumRepairAction]) &&
      !db.prepare("SELECT 1 FROM sobol_delegation_grants WHERE parent_order=?").get(rp.orderId));
    const tools=db.prepare("SELECT action_digest FROM sobol_tool_reservations WHERE work_order_id=?").all(rp.orderId);
    requireRepair(tools.length<=1 && tools.every(t=>t.action_digest===checksumRepairAction));
    const events=db.prepare(`SELECT payload_json,metadata_json FROM orchestration_events WHERE event_type='sobol.review.recorded'
      AND aggregate_kind='sobol' AND correlation_id=?`).all(rp.parentId);
    requireRepair(events.some(event=>{
      const {cmd,proof}=fact(JSON.parse(String(event.payload_json)).record);
      if(proof.proof!==rp.proof)return false;
      const value=healthEvidence(proof.evidence);
      return cmd.branch===rp.branch && cmd.key===rp.health && proof.decision==="repair" && proof.workOrderId===rp.parentId &&
        JSON.parse(String(event.metadata_json)).principal===proof.principal && cmd.criteriaOid===rp.criteriaOid &&
        cmd.artifactOid===rp.inputOid && value.payload===rp.payloadSha256 && value.protected===rp.protectedSha256 &&
        value.payload!==value.observed;
    }));
    const reviews=db.prepare("SELECT payload_json FROM orchestration_events WHERE event_type='sobol.review.recorded' AND aggregate_kind='sobol' AND correlation_id=?").all(rp.orderId);
    for(const review of reviews) checkResult(JSON.parse(String(review.payload_json)).record, rp);
  }
  requireRepair(!markers.size);
}
function shaString(value:string) { return createHash("sha256").update(value).digest("hex"); }
