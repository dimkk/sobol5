import type { OwnerOverview, OwnerProfileIntent } from "@t3tools/contracts/sobol-office";
import { hash, fail } from "./officeAuthority.ts";
import { qualificationDefinition, releaseSkill, selectSkillVersion, type Trial } from "./officeQualification.ts";
import { instanceId, type Graph } from "./orgTime.ts";
import { reviewWorker } from "./officeReviewerIdentity.ts";

type Member = NonNullable<ReturnType<Graph["nodes"]["get"]>>;
type Release = ReturnType<typeof releaseSkill>;
type Choice = NonNullable<OwnerOverview["methods"]>[number];
type Reference = NonNullable<OwnerProfileIntent["args"]["strategyRef"]>;

// Only reviewed, versioned instructions bundled with the installation can be
// shared. A work product, free text from a trial or a tool grant cannot travel.
export const methodCatalog = () => [
  {title:"Проверка результата",description:"Сверьте каждый критерий с итоговым файлом. Укажите проверку и наблюдение для каждого критерия, отдельно укажите пробелы."},
  {title:"Проверка исправления",description:"Воспроизведите исходный дефект. Проверьте исправление в тех же условиях и отдельно проверьте соседний сценарий."},
  {title:"Сверка после прерывания",description:"Сопоставьте подтверждённые операции с оставшейся частью цели. При неизвестном исходе внешнего действия запросите сверку до повтора."},
].map(method=>Object.freeze({...method,digest:hash({format:"sobol.method.v1",...method})}));

function adopted(member:Member) {
  const definition=qualificationDefinition(member);
  if(!definition || !member.text)return;
  const data=JSON.parse(member.text).officeV1;
  if(!data.procedure)return;
  const {release,definitionId,role}=data.procedure;
  try {
    if(role!==definition.role || definitionId!==definition.definitionId ||
       selectSkillVersion(definition.definitionDigest,release,"revert")!==release.parent)return;
    const method=methodCatalog().find(m=>m.digest===release.method);
    if(method)return {method,release:release as Release};
  }catch{return;}
}

// Only the pinned version and generic instruction enter the work order. The
// underlying trial, reviewers and other homes' identifiers stay in their scope.
export function orderProcedure(g:Graph,order:Member){
  const member=reviewWorker(g,order);
  const current=member && adopted(member);
  if(current)return {version:"sha256:"+current.release.digest,instruction:current.method.description};
}

function candidateReleases(passed:readonly Trial[],nowMs:number) {
  const releases=new Map<string,{release:Release;definitionId:string;role:string}>();
  for(const [i,left] of passed.entries()){
    if(!methodCatalog().some(m=>m.digest===left.exam.skillDigest))continue;
    const p=left.exam.profile;
    const key=hash([p.definitionId,p.definitionDigest,p.role,left.exam.skillDigest]);
    if(releases.has(key))continue;
    for(let j=i+1;j<passed.length;j++){
      const right=passed[j]!;
      if(left.exam.skillDigest!==right.exam.skillDigest||left.exam.branch!==right.exam.branch)continue;
      try{
        const release=releaseSkill(left,right,nowMs);
        releases.set(key,{release,definitionId:p.definitionId,role:p.role});
        break;
      }catch{continue;}
    }
  }
  return releases;
}

export function methodChoices(g:Graph,passed:readonly Trial[],nowMs:number){
  const releases=candidateReleases(passed.filter(t=>t.exam.branch===g.branch),nowMs);
  const choices:Array<{choice:Choice;release:Release}>=[];
  for(const member of g.nodes.values()){
    const def=qualificationDefinition(member);
    if(!def || !member.text)continue;
    const installed=adopted(member);
    const add=(action:Choice["action"],release:Release)=>{
      const method=methodCatalog().find(m=>m.digest===release.method)!;
      choices.push({choice:{memberId:instanceId(g.namespace,member.key),action,
        title:method.title,description:method.description,
        digest:"sha256:"+release.digest,parent:"sha256:"+release.parent},release});
    };
    if(installed){add("revert",installed.release);continue;}
    if(JSON.parse(member.text).officeV1.procedure)continue;
    for(const entry of releases.values())if(entry.definitionId===def.definitionId &&
      entry.role===def.role && entry.release.parent===def.definitionDigest)add("adopt",entry.release);
  }
  return choices;
}

export function reviseMethod(g:Graph,member:Member,ref:Reference,passed:readonly Trial[],nowMs:number){
  const definition=qualificationDefinition(member);
  const approved=methodChoices(g,passed,nowMs).find(({choice:c})=>c.memberId===instanceId(g.namespace,member.key)
    && c.action===ref.id && c.digest===ref.digest);
  if(!definition || !approved || !member.text)fail("EVIDENCE_INVALID","No current cross-house qualification for this method.");
  const release=approved.release;
  const next=selectSkillVersion(definition.definitionDigest,release,ref.id);
  const body=JSON.parse(member.text);
  const data=body.officeV1;
  if(ref.id==="adopt")data.procedure={definitionId:definition.definitionId,role:definition.role,release};
  else delete data.procedure;
  data.definitionRef.digest="sha256:"+next;
  return {...member,text:JSON.stringify(body)};
}
