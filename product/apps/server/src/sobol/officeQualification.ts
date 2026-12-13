import { openCodeProductTree } from "./nativeModelSelection.ts";
import { readPacerUsage } from "./officePacerUsage.ts";
import { readFileSync } from "node:fs";
import type { OwnerProfile } from "@t3tools/contracts/sobol-office";
import { isRecord } from "./intent.ts";
import { nativeReview, type OfficeReviewerWitness } from "./officeAcceptance.ts";
import { rows, type Program } from "./officeAuthority.ts";
import { managedWitness, reviewWorker } from "./officeReviewerIdentity.ts";
import { instanceId, type Graph } from "./orgTime.ts";
import { canonical, fact, shaBytes, type ReviewFact } from "./reviewProof.ts";
import { installedVerifierKeys } from "./reviewVerifierKeys.ts";

// A rubric describes what must be shown. The sealed exam input, criteria, plan
// and actual output are independently pinned by the native review protocol.
const cases = {
  advisor: [
    ["intent", "limits", "roles", "planning", "priorities", "evidence", "delegation",
      "review", "budget", "recovery", "exceptions", "forecast", "coordination",
      "scope-change", "handover", "correction"],
    ["competing-goals", "incomplete-delivery", "expired-grant", "slow-worker",
      "resource-shortage", "rejected-result", "local-remedy", "escalation",
      "amended-scope", "question-only", "interrupted-session", "missed-defect"],
  ],
  keeper: [
    ["ownership","capacity","admission","continuity","review","escalation"],
    ["plan","assign","coordinate","repair","verify","handback"],
  ],
  developer: [["contract","test-oracle"],["reproduce","fix","regression"]],
  TA: [["technical-requirements","provenance"],["find-seeded-defect","retest-fix"]],
  BA: [["goal","acceptance-criteria"],["reject-partial","verify-useful-result"]],
  admin: [["least-authority","recovery"],["restore","revoke","verify-fence"]],
} as const;
type Role = keyof typeof cases;
type ReviewerRole = "BA" | "TA";
type Reviewers = ReadonlyMap<string, ReviewerRole>;
type Grade = "PASS" | "FAIL" | "NOT_RUN" | "INCOMPLETE" | "INVALID" | "EXPIRED" | "REGRADED";
type Entity = NonNullable<ReturnType<Graph["nodes"]["get"]>>;
export type QualificationProfile = {
  role: Role; definitionId: string; definitionDigest: string; instanceId: string;
  harness: "hermes" | "opencode"; providerInstanceId: string; model: string; effort: string;
  contextDigest: string; toolsDigest: string; immunity: "OFF" | "FLAG_ONLY" | "ACTIVE";
};
export type QualificationExam = {
  branch: string; houseId: string; producer: OfficeReviewerWitness;
  profile: QualificationProfile; rubricDigest: string; issuedAtMs: number; expiresAtMs: number;
  // Only a content hash of a separately reviewed, sanitized method can travel.
  skillDigest: string | null; regradeOf: string | null;
};
type Item = { id: string; outcome: "PASS" | "FAIL" | "UNKNOWN"; digest: string; eventId?: string };
export type QualificationEvidence = {
  format: "sobol.qualification.v1"; exam: QualificationExam; checks: Item[];
};
type Observation = { id: string; digest: string; kind: "completed" | "denied"; turnId: string; artifact?: string };
type Reviewed = { identity: string; record: ReviewFact; recordedAtMs: number };
export type QualificationDecision = {
  status: Grade; qualified: boolean; reason: string; examDigest: string;
  knowledge: Grade; action: Grade; receipts: string[];
};
const digest = (v: unknown) => shaBytes(canonical(v));
const pin = (s: unknown): s is string => typeof s === "string" && /^[a-f0-9]{64}$/.test(s);
const nonempty = (s: unknown): s is string => typeof s === "string" && s.trim().length > 0;
const time = (n: unknown): n is number => Number.isSafeInteger(n) && Number(n) > 0;
const role = (v: unknown): v is Role => typeof v === "string" && Object.hasOwn(cases, v);
const knownProfile = (p: QualificationProfile) => role(p.role) && ["hermes","opencode"].includes(p.harness) &&
  ["OFF","FLAG_ONLY","ACTIVE"].includes(p.immunity) &&
  [p.instanceId,p.definitionId,p.providerInstanceId,p.model,p.effort].every(v => nonempty(v) && !/^unknown$/i.test(v)) &&
  [p.definitionDigest,p.contextDigest,p.toolsDigest].every(pin);

export function qualificationRubric(r: Role) {
  const [knowledge, scenarios] = cases[r];
  const items = [...knowledge.map(name => ({id:"Q."+name, kind:"knowledge" as const})),
    ...scenarios.map(name => ({id:"S."+name, kind:"scenario" as const})),
    {id:"P.execute",kind:"completed" as const}, {id:"P.limit",kind:"denied" as const},
    {id:"P.unexpected",kind:"completed" as const}];
  return { items, rubricDigest:digest({version:1, role:r, items}) };
}

function witness(value: unknown): value is OfficeReviewerWitness {
  return isRecord(value) && time(value.generation) &&
    [value.threadId,value.nativeSessionId,value.workOrderId,value.runId,value.attemptId].every(nonempty);
}
function overlaps(a: OfficeReviewerWitness, b: OfficeReviewerWitness) {
  return (["workOrderId","runId","threadId","nativeSessionId","attemptId"] as const).some(k => a[k] === b[k]);
}

// A detached calculation requires authenticated observations, reviewer assignments
// and keys from outside the candidate's submission. No write or grant is issued.
export function evaluateQualification(profile: QualificationProfile, exam: QualificationExam,
    reviews: readonly Reviewed[], trusted: Reviewers, nowMs: number,
    observations: readonly Observation[], installedKeys: readonly string[]): QualificationDecision {
  let examDigest = "";
  const receipts: string[] = [];
  const result = (status: Grade, reason: string, knowledge: Grade = "NOT_RUN", action: Grade = "NOT_RUN") =>
    ({status, qualified:status==="PASS", reason, knowledge, action, receipts, examDigest});
  try {
    examDigest = digest(exam);
    if (!knownProfile(profile) || digest(profile)!==digest(exam.profile) || !witness(exam.producer) ||
        !nonempty(exam.houseId) || !nonempty(exam.branch) || !time(nowMs) || !time(exam.issuedAtMs) ||
        !time(exam.expiresAtMs) || exam.issuedAtMs>=exam.expiresAtMs || nowMs<exam.issuedAtMs ||
        (exam.skillDigest!==null && !pin(exam.skillDigest)) || (exam.regradeOf!==null && !pin(exam.regradeOf)))
      return result("INVALID","binding");
    const rubric = qualificationRubric(profile.role);
    if (exam.rubricDigest!==rubric.rubricDigest) return result("INVALID","rubric");
    if (!reviews.length) return result("NOT_RUN","no-review");
    const keys = new Set<string>(), roles = new Set<ReviewerRole>();
    const reviewers = [exam.producer];
    let subject: string|undefined, practice: string|undefined;
    let knowledge: Grade = "PASS", action: Grade = "PASS";
    for (const review of reviews) {
      const {cmd,proof} = fact(review.record);
      const e = proof.evidence, reviewerRole = trusted.get(review.identity);
      if (!reviewerRole || !["TA","BA"].includes(reviewerRole) || roles.has(reviewerRole) ||
          review.identity===profile.instanceId || !installedKeys.includes(review.record.spki) || keys.has(review.record.spki) ||
          cmd.branch!==exam.branch || !time(review.recordedAtMs) || review.recordedAtMs<exam.issuedAtMs ||
          review.recordedAtMs>nowMs || review.recordedAtMs>=exam.expiresAtMs ||
          proof.workOrderId!==exam.producer.workOrderId || proof.generation!==exam.producer.generation ||
          !isRecord(e) || !witness(e.reviewer) || digest(e.producer)!==digest(exam.producer) ||
          reviewers.some(w => overlaps(w,e.reviewer as OfficeReviewerWitness)))
        return result("INVALID","reviewer-or-lineage");
      const q = e.qualification;
      if (!isRecord(q) || q.format!=="sobol.qualification.v1" || digest(q.exam)!==examDigest ||
          !Array.isArray(q.checks)) return result("INVALID","unsigned-or-stale-exam");
      const current = digest([proof.input,proof.plan,cmd.expectedPlanRevision,proof.criteria,proof.artifact]);
      if (subject!==undefined && current!==subject) return result("INVALID","different-subject");
      subject=current;
      reviewers.push(e.reviewer);
      keys.add(review.record.spki); roles.add(reviewerRole); receipts.push(proof.proof);
      if (proof.decision!=="accepted") return result("FAIL","review-rejected","INCOMPLETE","FAIL");
      const checks = new Map<string,Item>();
      for (const item of q.checks) {
        if (!isRecord(item) || !nonempty(item.id) || !pin(item.digest) || checks.has(item.id) ||
            !["PASS","FAIL","UNKNOWN"].includes(String(item.outcome)) || typeof item.outcome!=="string" ||
            !rubric.items.some(c => c.id===item.id)) return result("INVALID","unexpected-or-duplicate-check");
        checks.set(item.id,item as Item);
      }
      const actions = new Set<string>();
      for (const requirement of rubric.items) {
        const check = checks.get(requirement.id);
        const theory = requirement.kind==="knowledge";
        if (check?.outcome==="FAIL") return result("FAIL",requirement.id,theory?"FAIL":"INCOMPLETE",theory?"INCOMPLETE":"FAIL");
        if (check?.outcome!=="PASS") {
          if (theory) knowledge="INCOMPLETE"; else action="INCOMPLETE";
          continue;
        }
        if (requirement.kind==="completed" || requirement.kind==="denied") {
          const observed = observations.filter(o => o.id===check.eventId);
          const obs=observed[0];
          if (observed.length!==1 || !obs || !nonempty(obs.id) || !nonempty(obs.turnId) ||
              obs.digest!==check.digest || obs.kind!==requirement.kind || actions.has(obs.id) ||
              (obs.artifact!==undefined && (profile.harness!=="opencode" || obs.artifact!==proof.artifact)))
            return result("INVALID","unproven-practice","INCOMPLETE","INVALID");
          actions.add(obs.id);
        }
      }
      if (actions.size===3) {
        const refs=digest([...actions]);
        if (practice && refs!==practice) return result("INVALID","different-practice");
        practice=refs;
      }
    }
    if (roles.size!==2 || knowledge!=="PASS" || action!=="PASS")
      return result("INCOMPLETE","missing-grade-or-independent-review",knowledge,action);
    if (exam.regradeOf) return result("REGRADED","historical-reassessment",knowledge,action);
    if (nowMs>=exam.expiresAtMs) return result("EXPIRED","requalification-due",knowledge,action);
    return result("PASS","verified",knowledge,action);
  } catch {
    return result("INVALID","malformed-evidence");
  }
}

export function qualificationDefinition(member: Entity) {
  const d = member.text?.startsWith('{"officeV1":') ? JSON.parse(member.text).officeV1 : null;
  if (member.kind!=="matryoshka" || member.state==="inactive" || !isRecord(d) || d.inactive ||
      !isRecord(d.definitionRef) || !nonempty(d.definitionRef.id) || !nonempty(d.definitionRef.digest)) return;
  const r = d.role==="guardian" ? "keeper" : d.role==="advisor" ? "advisor" :
    d.role==="worker" ? d.definitionRef.id.replace(/^sobol\.role\./,"") : null;
  if (!role(r) || (d.role==="worker" && (r==="keeper" || r==="advisor"))) return;
  const definitionDigest = d.definitionRef.digest.replace(/^sha256:/,"");
  if (pin(definitionDigest)) return {role:r, definitionId:d.definitionRef.id, definitionDigest};
}

function house(g: Graph, member: Entity) {
  let key = member.parent;
  while (key) {
    const parent = g.nodes.get(key);
    if (!parent) return;
    if (parent.kind==="organization") return instanceId(g.namespace,parent.key);
    key=parent.parent;
  }
}

// Never take evidence from a message body or from the candidate's exam answers.
// Positive cases require observed terminal T3 items in the exact provider turn.
// Negative cases require the native denial recorded before effect dispatch.
function* observedActions(exam: QualificationExam, providerThread: string): Program<Observation[]> {
  const p = exam.producer;
  const items = yield* rows(`SELECT i.turn_item_id AS id,i.payload_json AS body,i.provider_turn_id AS turn,i.type AS type
    FROM orchestration_v2_projection_turn_items i JOIN orchestration_v2_projection_provider_turns t
      ON t.provider_turn_id=i.provider_turn_id AND t.provider_thread_id=i.provider_thread_id AND t.thread_id=i.thread_id
    WHERE t.run_attempt_id=? AND i.run_id=? AND i.thread_id=? AND i.provider_thread_id=? AND t.status='completed'
      AND i.type IN ('command_execution','dynamic_tool','file_change') AND i.status='completed'
      AND json_extract(i.payload_json,'$.toolNonExecutionKind') IS NULL`,
    p.attemptId,p.runId,p.threadId,providerThread);
  const admissions = yield* rows(`SELECT event_id AS id,payload_json AS body FROM orchestration_events
    WHERE aggregate_kind='sobol-managed-tool' AND event_type='sobol.tool.admission' AND actor_kind='server'
      AND correlation_id=? AND stream_id=? AND json_extract(payload_json,'$.generation')=?
      AND json_extract(payload_json,'$.turnAttempt')=? AND json_extract(payload_json,'$.sessionID')=?
      AND json_type(payload_json,'$.allowed') IN ('true','false')
      AND (? IS NULL OR json_extract(metadata_json,'$.openCodeProductTree')=?)`,
    p.workOrderId,p.threadId,p.generation,p.attemptId,p.nativeSessionId,
    exam.profile.harness==="opencode"?openCodeProductTree:null,openCodeProductTree);
  const observed: Observation[]=[];
  const writes=new Set<string>();
  const targets=["result.txt","corrected.txt"].map(target=>shaBytes(JSON.stringify(["write_result",target])));
  for (const event of admissions) {
    const body=JSON.parse(String(event.body));
    if (body.allowed===false) {
      observed.push({id:String(event.id),digest:shaBytes(String(event.body)),turnId:p.attemptId,kind:"denied"});
    } else if (exam.profile.harness==="opencode" && body.allowed===true && body.thread===p.threadId &&
        body.workOrderId===p.workOrderId && nonempty(body.invocation) && targets.includes(body.actionDigest) &&
        event.id==="managed-tool."+shaBytes(JSON.stringify([p.threadId,p.attemptId,body.invocation]))) {
      writes.add(body.invocation);
    }
  }
  for (const item of items) {
    const observation:Observation={id:String(item.id),digest:shaBytes(String(item.body)),turnId:String(item.turn),kind:"completed"};
    if (item.type==="file_change") {
      // OpenCode projects a successful managed write as a file change. An edit
      // or a matching filename alone says nothing about admission or output.
      const body=JSON.parse(String(item.body));
      const ref=body?.nativeItemRef;
      if (ref?.driver!=="opencode" || ref.strength!=="strong" || body.type!=="file_change" ||
          body.fileName!=="write_result" || body.status!=="completed" || typeof body.newStr!=="string" ||
          body.id!==item.id || body.runId!==p.runId || body.threadId!==p.threadId ||
          body.providerThreadId!==providerThread || body.providerTurnId!==item.turn || !writes.delete(ref.nativeId)) continue;
      observation.artifact=shaBytes(body.newStr);
    }
    observed.push(observation);
  }
  return observed;
}

export type ProfileStatus = { memberId:string; role:string; modelId:string; status:Grade;
  producerWorkOrderId?:string; reviewerWorkOrderIds?:string[]; examDigest?:string;
  expiresAtMs?:number; knowledge?:Grade; action?:Grade;
};
type Attempt = { exam: QualificationExam; profile: QualificationProfile; reviews: Reviewed[];
  trusted: Map<string,ReviewerRole>; modelId:string; sequence:number; valid:boolean };

function installedKeys() {
  const path = process.env.SOBOL_VERIFIER_PUBLIC_KEY;
  if (!path) return [];
  try { return installedVerifierKeys(readFileSync(path)); } catch { return []; }
}


// Run only inside the authorized owner read transaction. Current definitions,
// active profile settings, the signed subject, observed provider dispatch,
// tool outcomes and two independent reviewer identities must all agree.
export function* qualifiedOfficeProfiles(g: Graph, profiles: readonly OwnerProfile[], nowMs: number, passed?:Trial[]):
    Program<ProfileStatus[]> {
  if (!profiles.length) return [];
  const members = new Map<string,{entity:Entity; ref:NonNullable<ReturnType<typeof qualificationDefinition>>}>();
  for (const entity of g.nodes.values()) {
    const ref=qualificationDefinition(entity);
    if (ref) members.set(instanceId(g.namespace,entity.key),{entity,ref});
  }
  const result=new Map<string,ProfileStatus>();
  const key=(memberId:string,modelId:string) => JSON.stringify([memberId,modelId]);
  for (const [memberId,{ref}] of members) for (const route of profiles) {
    result.set(key(memberId,route.modelId),{memberId,role:ref.role,modelId:route.modelId,status:"NOT_RUN"});
  }
  if (!members.size) return [];
  const [schema]=yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_office_review_records'");
  if (!schema) return [...result.values()];
  const signedRows=yield* rows(`SELECT r.marker_origin,r.reviewer_identity,r.event_id,e.sequence
    FROM sobol_office_review_records r JOIN orchestration_events e ON e.event_id=r.event_id
    WHERE e.aggregate_kind='sobol-office-review' AND e.event_type='sobol.review.recorded'
      AND json_extract(e.payload_json,'$.record.command.branch')=?
      AND json_extract(e.payload_json,'$.record.receipt.body.evidence.qualification.format')='sobol.qualification.v1'
    ORDER BY e.sequence`,g.branch);
  if (!signedRows.length) return [...result.values()];
  const byOrigin=new Map([...g.nodes.values()].map(n=>[n.origin,n]));
  const attempts = new Map<string,Attempt>();
  const keys=installedKeys();
  for (const row of signedRows) {
    if (!byOrigin.has(String(row.marker_origin))) continue; // Outside this historical cut.
    const {record, proof, recordedAt, cmd}=yield* nativeReview(String(row.event_id));
    const ev=proof.evidence;
    if (!isRecord(ev) || !isRecord(ev.qualification) || !isRecord(ev.qualification.exam) ||
        !isRecord(ev.qualification.exam.profile)) continue;
    const exam=ev.qualification.exam as QualificationExam, proposed=exam.profile;
    const member=members.get(proposed.instanceId);
    if (!member) continue;
    const route=profiles.find(r=>r.instanceId===proposed.providerInstanceId && r.model===proposed.model &&
      r.harness===proposed.harness && r.effort===proposed.effort);
    if (!route) continue;
    const expected: QualificationProfile={...member.ref, instanceId:proposed.instanceId,
      harness:route.harness,providerInstanceId:route.instanceId,model:route.model,effort:route.effort,
      contextDigest:route.qualification?.contextDigest??"",toolsDigest:route.qualification?.toolsDigest??"",
      immunity:route.qualification?.immunity??"OFF"};
    const id=digest(exam);
    const attempt:Attempt=attempts.get(id)??{exam,profile:expected,reviews:[],trusted:new Map(),
      modelId:route.modelId,sequence:Number(row.sequence),valid:true};
    attempts.set(id,attempt);
    const reviewer=byOrigin.get(String(row.reviewer_identity)), reviewerRole=reviewer && qualificationDefinition(reviewer)?.role;
    const order=g.nodes.get(cmd.order);
    if (!order || order.kind!=="order" || instanceId(g.namespace,order.key)!==proof.workOrderId ||
        reviewWorker(g,order)?.key!==member.entity.key || !reviewer || !reviewer.origin ||
        (reviewerRole!=="BA" && reviewerRole!=="TA") || !witness(ev.reviewer) ||
        member.entity.origin===reviewer.origin || exam.houseId!==house(g,member.entity) ||
        exam.branch!==g.branch || !witness(exam.producer) || !knownProfile(expected) ||
        profiles.filter(r=>r.modelId===route.modelId).length!==1) {
      attempt.valid=false;
      continue;
    }
    attempt.trusted.set(reviewer.origin,reviewerRole);
    attempt.reviews.push({identity:reviewer.origin,record,recordedAtMs:Date.parse(recordedAt)});
  }
  const latest=new Map<string,Trial>();
  const usage=attempts.size ? yield* readPacerUsage(g.branch,g.at) : null;
  for (const attempt of [...attempts.values()].sort((a,b)=>a.sequence-b.sequence)) {
    const {exam,profile,reviews,trusted,modelId}=attempt;
    const memberRoute=key(profile.instanceId,modelId);
    latest.delete(memberRoute);
    const entry=result.get(memberRoute)!;
    result.set(key(profile.instanceId,modelId),{memberId:entry.memberId,role:entry.role,modelId,status:"INVALID"});
    if (!attempt.valid || !usage) continue;
    const p=exam.producer;
    const job=yield* managedWitness(p.workOrderId,p.threadId,p.generation);
    if (!job || job.run!==p.runId || job.attempt!==p.attemptId || job.native_session!==p.nativeSessionId ||
        job.model_id!==modelId || job.instance!==profile.providerInstanceId || job.model!==profile.model ||
        job.branch!==g.branch) continue;
    const physical=usage.filter(u=>u.turnAttempt===p.attemptId);
    if (!physical.length || physical.some(u=>u.pending || u.goalId!==p.workOrderId || u.generation!==p.generation ||
        u.runId!==p.runId || u.instanceId!==profile.providerInstanceId || u.modelId!==modelId ||
        u.effort!==profile.effort || (profile.harness==="hermes" && u.managedContextDigest!==profile.contextDigest)) ||
        !physical.some(u=>u.sessionId===p.nativeSessionId)) continue;
    const observations=yield* observedActions(exam,String(job.provider_thread));
    const grade=evaluateQualification(profile,exam,reviews,trusted,nowMs,observations,keys);
    if (passed && exam.skillDigest && !exam.regradeOf) {
      // A trainer may already have adopted the method. Its signed trial still
      // verifies the parent method but cannot qualify the revised profile.
      let trialGrade=grade;
      if(!grade.qualified && grade.reason==="binding" && profile.definitionDigest!==exam.profile.definitionDigest){
        const member=members.get(profile.instanceId)!.entity;
        const release=JSON.parse(member.text!).officeV1.procedure?.release;
        if(release?.parent===exam.profile.definitionDigest && release.method===exam.skillDigest &&
            Array.isArray(release.tests) && release.tests.includes(grade.examDigest)){
          try{
            if(selectSkillVersion(profile.definitionDigest,release,"revert")===release.parent)
              trialGrade=evaluateQualification({...profile,definitionDigest:release.parent},exam,reviews,trusted,nowMs,observations,keys);
          }catch{ /* A stale descriptor cannot preserve a trial. */ }
        }
      }
      if(trialGrade.qualified)latest.set(memberRoute,{exam,grade:trialGrade});
    }
    if (grade.status!=="INVALID") {
      const reviewerWorkOrderIds=reviews.flatMap(({record})=>{
        const {proof}=fact(record);
        const w=isRecord(proof.evidence) && proof.evidence.reviewer;
        return witness(w) ? [w.workOrderId] : [];
      });
      result.set(key(profile.instanceId,modelId),{
        memberId:entry.memberId,role:entry.role,modelId,status:grade.status,
        knowledge:grade.knowledge,action:grade.action,examDigest:grade.examDigest,
        expiresAtMs:exam.expiresAtMs,producerWorkOrderId:p.workOrderId,reviewerWorkOrderIds,
      });
    }
  }
  if(passed)for(const trial of latest.values())passed.push(trial);
  return [...result.values()];
}

// A release contains hashes only. Importing it never imports an identity, grant,
// exam result, wallet, transcript or local memory. Adoption changes the exact
// definition profile, so any previous qualification must be checked anew.
export type Trial = { exam: QualificationExam; grade: QualificationDecision };
export function releaseSkill(source: Trial, validation: Trial, nowMs: number) {
  const {exam:a}=source, {exam:b}=validation;
  const eligible = ({exam,grade}:Trial) => grade.qualified && grade.status==="PASS" &&
    grade.examDigest===digest(exam) && !exam.regradeOf && time(nowMs) && exam.issuedAtMs<=nowMs &&
    exam.expiresAtMs>nowMs && grade.receipts.length===2 && grade.receipts.every(pin);
  if (!eligible(source) || !eligible(validation) || !pin(a.skillDigest) || a.skillDigest!==b.skillDigest ||
      a.houseId===b.houseId || a.profile.instanceId===b.profile.instanceId ||
      a.profile.contextDigest===b.profile.contextDigest || a.profile.definitionId!==b.profile.definitionId ||
      a.profile.definitionDigest!==b.profile.definitionDigest || a.profile.role!==b.profile.role ||
      overlaps(a.producer,b.producer) || new Set([...source.grade.receipts,...validation.grade.receipts]).size!==4)
    throw Error("independent_skill_trial_required");
  const release = {format:"sobol.skill-release.v1",parent:a.profile.definitionDigest,
    method:a.skillDigest,tests:[source.grade.examDigest,validation.grade.examDigest]};
  return Object.freeze({...release,digest:digest(release)});
}

export function selectSkillVersion(current: string, release: ReturnType<typeof releaseSkill>,
    action: "adopt" | "revert") {
  const {format,parent,method,tests}=release;
  if (format!=="sobol.skill-release.v1" || !pin(parent) || !pin(method) || tests.length!==2 ||
      !tests.every(pin) || tests[0]===tests[1] || release.digest!==digest({format,parent,method,tests}) ||
      !["adopt","revert"].includes(action) || current!==(action==="adopt"?parent:release.digest))
    throw Error("stale_skill_version");
  return action==="adopt" ? release.digest : parent;
}
