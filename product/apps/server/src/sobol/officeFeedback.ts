import type { OwnerOverview } from "@t3tools/contracts/sobol-office";
import { OfficeFault, rows, type Program } from "./officeAuthority.ts";
import { nativeReview, officeReviewState, type OfficeReviewState } from "./officeAcceptance.ts";
import { isRecord } from "./intent.ts";
import { instanceId, pausedOrgMembers, type Graph } from "./orgTime.ts";

export type FeedbackMode = "OFF" | "FLAG_ONLY" | "ACTIVE";
export function feedbackMode(value=process.env.SOBOL_FEEDBACK):FeedbackMode {
  return value==="ACTIVE"||value==="OFF"?value:"FLAG_ONLY";
}

// These predicates report observations, not verdicts about a model's intentions.
// Only a signed rejection bound to the exact sealed output can start a repair.
type Evidence = {
  ended?:boolean; accepted?:boolean; continuationLost?:boolean; denied?:boolean;
  blocked?:boolean; missingEvidence?:boolean; repeated?:boolean; planMissing?:boolean;
  approvalRepeated?:boolean; redundantChildren?:boolean; managerMissing?:boolean;
  scopeDrift?:boolean; orphanResults?:boolean; unplannedDelegation?:boolean;
  missingAssignee?:boolean; invalidReview?:boolean; unpublished?:boolean; incompleteHandoff?:boolean;
};
type Rule = { family:"work"|"coordination"|"house"; when:(f:Evidence)=>boolean|undefined; detail:string };
export const feedbackRules = {
  outcome:{family:"work",when:f=>f.ended && f.accepted===false,detail:"Работа завершилась без подтверждения результата. Сверьте критерии приёмки."},
  continuation:{family:"work",when:f=>f.continuationLost,detail:"У обязательства нет подтверждённого продолжения. Проверьте незавершённый ход."},
  authority:{family:"work",when:f=>f.denied,detail:"Операция отклонена. Подберите разрешённое действие в рамках поручения."},
  obstacle:{family:"work",when:f=>f.blocked,detail:"Исполнение прервано. Проверьте доступные способы продолжения."},
  evidence:{family:"work",when:f=>f.missingEvidence,detail:"Отсутствует результат, который можно передать на проверку."},
  repetition:{family:"work",when:f=>f.repeated,detail:"Несколько раз отправлен одинаковый запрос. Проверьте, изменилось ли состояние."},
  plan:{family:"work",when:f=>f.planMissing,detail:"У выполненного поручения нет подтверждённого плана."},
  approvals:{family:"work",when:f=>f.approvalRepeated,detail:"Обнаружены повторные запросы одного решения."},
  decomposition:{family:"work",when:f=>f.redundantChildren,detail:"Есть повторяющиеся подзадачи с одинаковыми критериями. Проверьте, нужна ли репликация."},
  oversight:{family:"coordination",when:f=>f.managerMissing,detail:"У модуля нет действующего хранителя."},
  scope:{family:"coordination",when:f=>f.scopeDrift,detail:"Связь с исходным поручением требует сверки."},
  synthesis:{family:"coordination",when:f=>f.orphanResults,detail:"Дочерние результаты готовы. Нужна проверка общей цели."},
  jointPlan:{family:"coordination",when:f=>f.unplannedDelegation,detail:"Поручение разделено без общего плана."},
  responsibility:{family:"house",when:f=>f.missingAssignee,detail:"У поручения нет действующего исполнителя."},
  independentReview:{family:"house",when:f=>f.invalidReview,detail:"Решение больше не подтверждает текущую версию результата."},
  publication:{family:"house",when:f=>f.unpublished,detail:"Завершённый ход не связан с опубликованным результатом."},
  handoff:{family:"house",when:f=>f.incompleteHandoff,detail:"У передачи отсутствует подтверждённая версия критериев."},
} satisfies Record<string,Rule>;

export function diagnose(workOrderId:string,facts:Evidence,mode:FeedbackMode,held:boolean) {
  if(mode==="OFF")return [];
  return Object.entries(feedbackRules).flatMap(([kind,r])=>r.when(facts)?
    [{workOrderId,kind,status:held?"held":"flagged",detail:r.detail}]:[]);
}

// A signed repair has one immutable (order_id, repair_marker). Replaying
// a terminal event can wake a queued sibling but cannot authorize a repair.
export function correctionAdvice(mode:FeedbackMode, priorRepairs:number) {
  if(mode!=="ACTIVE" || priorRepairs!==0)return undefined;
  return "Recheck the original criteria against the signed review. Address the specific defect, preserve useful work, and return evidence for fresh independent review. Do not repeat an unresolved external action.";
}

export function* officeSignals(g:Graph,cut:number,trace:OwnerOverview["trace"],goals:OwnerOverview["goals"],
  mode=feedbackMode(), reviews?:OfficeReviewState):Program<OwnerOverview["signals"]> {
  const out:OwnerOverview["signals"]=[];
  const paused=pausedOrgMembers(g);
  const byOrder=new Map(trace.map(t=>[t.workOrderId,t]));
  const {accepted:done,rejected,stale}=reviews??(yield* officeReviewState(g,cut));
  type Node=NonNullable<ReturnType<Graph["nodes"]["get"]>>;
  const associated=new Map<string,Node[]>(),children=new Map<string,Node[]>();
  const add=(m:Map<string,Node[]>,key:string,n:Node)=>{const a=m.get(key)??[];a.push(n);m.set(key,a);};
  for(const n of g.nodes.values()){
    if(n.parent)add(associated,n.parent,n);
    if(n.kind==="order")for(const link of n.links)if(link.rel==="parent-order")add(children,link.to,n);
  }
  const repeated=new Set<string>(),denied=new Set<string>();
  const tables=new Set((yield* rows("SELECT name FROM sqlite_schema WHERE type='table'")).map(t=>t.name));
  if(tables.has("sobol_control_native_physical")){
    const calls=yield* rows(`SELECT p.work_order_id FROM sobol_control_native_physical p
      JOIN sobol_control_charges c ON c.attempt=p.attempt WHERE c.branch=?
      GROUP BY p.work_order_id,p.turn_attempt,p.body_digest HAVING count(*)>=3`,g.branch);
    for(const c of calls)repeated.add(String(c.work_order_id));
  }
  if(tables.has("orchestration_events")&&tables.has("sobol_control_native_orders")){
    const refused=yield* rows(`SELECT DISTINCT j.order_id FROM sobol_control_native_orders j
      JOIN sobol_control_activations a ON a.id=j.activation
      JOIN orchestration_events e ON e.stream_id=j.thread AND e.aggregate_kind='sobol-managed-tool'
      WHERE a.branch=? AND json_extract(e.payload_json,'$.allowed')=0`,g.branch);
    for(const r of refused)denied.add(String(r.order_id));
  }
  for(const goal of goals)if(goal.decision==="escalate"||goal.decision==="switch")
    out.push({workOrderId:goal.id,kind:"resources",status:goal.decision,
      detail:goal.decision==="switch"?"Доступен другой допущенный профиль.":"Для результата не хватает подтверждённого ресурса или допуска."});
  if(mode==="OFF")return out;
  for(const order of g.nodes.values()){
    if(order.kind!=="order")continue;
    const id=instanceId(g.namespace,order.key),observed=byOrder.get(id);
    const items=associated.get(order.key)??[],sub=children.get(order.key)??[];
    const hasPlan=items.some(i=>i.kind==="plan"),ended=observed?.status==="completed";
    const parent=order.parent?g.nodes.get(order.parent):undefined;
    const hasOutput=items.some(i=>i.kind==="artifact"&&i.state!=="input");
    const handoff=order.links.find(link=>link.rel==="parent-order");
    const decisions=items.filter(n=>n.kind==="decision"&&n.state==="requested"&&n.text);
    const drafts=sub.map(n=>n.text).filter(Boolean);
    const held=paused.has(order.key);
    const module=parent?.parent?g.nodes.get(parent.parent):undefined;
    const guardian=module?.links.find(link=>link.rel==="guardian");
    const facts:Evidence={ended,accepted:done.has(order.key),denied:denied.has(id),
      blocked:observed?.status==="failed",repeated:repeated.has(id),
      missingEvidence:ended&&!hasOutput&&!done.has(order.key),planMissing:ended&&!hasPlan,
      approvalRepeated:decisions.length>new Set(decisions.map(n=>n.text)).size,
      redundantChildren:drafts.length>new Set(drafts).size,
      managerMissing:module?.kind==="organization"&&module.parent!==null&&(!guardian||!g.nodes.has(guardian.to)),
      scopeDrift:!!handoff&&!g.nodes.has(handoff.to),orphanResults:sub.length>0&&sub.every(n=>done.has(n.key))&&!done.has(order.key),
      unplannedDelegation:sub.length>0&&!hasPlan,missingAssignee:parent?.kind!=="matryoshka"&&!order.links.some(l=>l.rel==="assigned"),
      invalidReview:stale.has(order.key)&&!done.has(order.key),unpublished:ended&&hasOutput&&!items.some(n=>n.kind==="artifact"&&n.state==="published"),
      incompleteHandoff:!!handoff&&!items.some(i=>i.kind==="criteria")&&!order.text?.includes('"criteriaRef"'),
      // Native cancellation and interruption share the paused observation.
      // An actual scope fence is intentional and never requests intervention.
      continuationLost:(observed?.status==="failed"||observed?.status==="paused")&&!held&&!done.has(order.key)};
    out.push(...diagnose(id,facts,mode,held));
  }
  if(tables.has("sobol_control_native_orders")){
    const repairs=yield* rows(`SELECT j.thread,j.order_id,j.order_key,j.attempt,j.run,j.native_session,j.settled,a.status,a.generation+1 AS generation,
        EXISTS(SELECT 1 FROM sobol_control_native_results r WHERE r.thread=j.thread) AS produced
      FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
      WHERE a.branch=? AND j.repair_marker IS NOT NULL`,g.branch);
    for(const r of repairs){
      const key=String(r.order_key),id=String(r.order_id);
      const result=done.get(key),trace=byOrder.get(id);
      let accepted=false;
      if(r.produced&&r.settled&&result&&trace?.status==="completed"&&trace.threadId===r.thread&&
          trace.runId===r.run&&trace.attemptId===r.attempt&&tables.has("sobol_control_native_physical")&&
          tables.has("sobol_control_charge_evidence")){
        try{
          const {proof,cmd}=yield* nativeReview(result.eventId);
          const producer=isRecord(proof.evidence)?proof.evidence.producer:null;
          if(isRecord(producer)&&producer.threadId===r.thread&&producer.workOrderId===id&&producer.runId===r.run&&
            producer.attemptId===r.attempt&&producer.nativeSessionId===r.native_session&&producer.generation===r.generation&&
            cmd.branch===g.branch&&cmd.order===key&&cmd.result===result.artifactKey&&cmd.artifactOid===result.oid)
            accepted=!!(yield* rows(`SELECT 1 FROM sobol_control_native_results output
              JOIN sobol_control_native_grants grant_row ON grant_row.thread=output.thread
              JOIN sobol_control_native_physical p ON p.turn_attempt=grant_row.turn_attempt
              JOIN sobol_control_charge_evidence e ON e.attempt=p.attempt
              WHERE output.thread=? AND output.artifact_key=? AND output.oid=? AND p.turn_attempt=?
                AND p.work_order_id=? AND p.generation=? AND p.kind='primary' AND p.session_id=?
                AND e.action='settle' AND e.branch=? AND e.work=? AND e.rev<=? LIMIT 1`,
              trace.threadId,result.artifactKey,result.oid,String(r.attempt),id,Number(r.generation),
              String(r.native_session),g.branch,key,g.at)).length;
        }catch(error){if(!(error instanceof OfficeFault))throw error;}
      }
      // A repeated rejection addresses only the repair observed at this cut.
      // An earlier result may even have identical bytes on another thread.
      if(r.produced && r.settled && rejected.has(key) && trace?.status==="completed" &&
          trace.threadId===r.thread && trace.runId===r.run && trace.attemptId===r.attempt){
        out.push({workOrderId:id,kind:"repair",status:"rejected",
          detail:"Независимая проверка отклонила исправление. Изучите замечание и выберите следующий шаг."});
        continue;
      }
      const status=accepted?"rechecked":r.produced?"awaiting-review":r.attempt?"started":
        paused.has(key)||r.status==="cancelled"?"held":"queued";
      out.push({workOrderId:id,kind:"repair",status,detail:accepted?
        "Независимая проверка подтвердила исправленный результат.":"Исправление связано с подписанным замечанием. Новая проверка ещё не подтверждена."});
    }
  }
  return out;
}
