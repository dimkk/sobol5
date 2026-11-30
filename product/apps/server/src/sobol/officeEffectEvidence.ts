// Verify exactly the Ed25519 receipt bytes in the synchronous native SQLite writer.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { createPublicKey, verify } from "node:crypto";
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { readFileSync } from "node:fs";
import { canonical as signedCanonical, shaBytes } from "./reviewProof.ts";
import { installedVerifierKeys } from "./reviewVerifierKeys.ts";
import { attentionItems } from "./officeAttention.ts";
import { fail, hash, rows, type Program } from "./officeAuthority.ts";
import { instanceId, retainExternalObservation, type Graph } from "./orgTime.ts";

const sha=/^sha256:[a-f0-9]{64}$/;
const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const keys=["schemaVersion","receiverAuthority","manifestDigest","effectOrigin","effectDigest","operationId","actionDigest","outcome","physicalCalls","uniqueEffects","ledgerDigest"];
const isRecord=(value:unknown):value is Record<string,unknown>=>value!==null && typeof value==="object" && !Array.isArray(value);
const invalid=()=>fail("EVIDENCE_INVALID","A current independently signed, scoped external witness is required");
function signedObservation(value:unknown){
  if(!isRecord(value) || Object.keys(value).length!==2 || !isRecord(value.body) || typeof value.signature!=="string")return invalid();
  const body=value.body;
  if(Object.keys(body).length!==keys.length || !keys.every(key=>Object.hasOwn(body,key)) ||
    body.schemaVersion!=="sobol.external-effect.receipt.v1" || typeof body.receiverAuthority!=="string" ||
    !/^[0-9a-f]{32}$/.test(body.receiverAuthority) || typeof body.effectOrigin!=="string" || body.effectOrigin.length>192 ||
    typeof body.operationId!=="string" || !uuid.test(body.operationId) || ![body.manifestDigest,body.effectDigest,body.actionDigest,body.ledgerDigest]
    .every(v=>typeof v==="string" && sha.test(v)) || body.physicalCalls!==1 ||
    !((body.outcome==="applied" && body.uniqueEffects===1) || (body.outcome==="not_applied" && body.uniqueEffects===0)))return invalid();
  const path=process.env.SOBOL_VERIFIER_PUBLIC_KEY;
  if(!path)return invalid();
  try {
    const keys=installedVerifierKeys(readFileSync(path));
    const signature=Buffer.from(value.signature,"base64");
    if(signature.length!==64 || signature.toString("base64")!==value.signature)return invalid();
    const bytes=Buffer.from(signedCanonical(body));
    const matches=keys.filter(spki=>verify(null,bytes,createPublicKey({key:Buffer.from(spki,"base64"),type:"spki",format:"der"}),signature));
    if(matches.length!==1)return invalid();
    return {body,signature:value.signature,principal:"verifier:"+shaBytes(Buffer.from(matches[0]!,"base64"))};
  } catch {return invalid();}
}
export function* prepareExternalObservation(branch:string,namespace:string,local:string,value:unknown){
  const verified=signedObservation(value);
  const [restore]=yield* rows("SELECT manifest_digest FROM sobol_control_restores WHERE branch=?",branch);
  if(!restore || verified.body.receiverAuthority!==local || verified.body.manifestDigest!==restore.manifest_digest)return invalid();
  const request="sobol.effectEvidence:"+hash([namespace,verified.body.effectOrigin,verified.body.effectDigest]);
  const stamp=hash(verified);
  const [prior]=yield* rows("SELECT digest,reply FROM sobol_org_receipts WHERE request=?",request);
  if(prior && prior.digest!==stamp)return invalid();
  return {verified,request,stamp,prior:prior?JSON.parse(String(prior.reply)).result:null};
}
type Prepared={verified:ReturnType<typeof signedObservation>;request:string;stamp:string};
export function* registerExternalObservation(g:Graph,prepared:Prepared):Program<unknown>{
  const {verified,request,stamp}=prepared;
  const {body}=verified;
  const effects=[...g.nodes.values()].filter(e=>e.kind==="effect" && e.key.startsWith("n.") && e.text);
  const matching=effects.filter(e=>{
    try {const native=JSON.parse(e.text!);return native.format==="sobol.native-tool-effect.v1" && native.operationId===body.operationId;} catch {return false;}
  });
  const subject=matching[0];
  if(matching.length!==1 || !subject || subject.state!=="reconcile" || subject.origin!==body.effectOrigin ||
     "sha256:"+hash(subject)!==body.effectDigest || JSON.parse(subject.text!).actionDigest!==body.actionDigest)return invalid();
  const attention=attentionItems(g,new Set([subject.key]),{kinds:["decision_request"]});
  if(attention.length!==1)return invalid();
  const evidence=yield* retainExternalObservation(g,subject.key,request,verified);
  const result={evidenceRef:{id:instanceId(g.namespace,evidence.key),digest:"sha256:"+evidence.digest},
    decisionRequestId:attention[0]!.id,effectOrigin:subject.origin,branchRevision:evidence.at};
  yield* rows("INSERT INTO sobol_org_receipts(request,digest,reply) VALUES(?,?,?)",request,stamp,JSON.stringify({
    format:"sobol.local-effect-evidence.v1",namespace:g.namespace,branch:g.branch,version:evidence.digest,verified,result}));
  return result;
}
