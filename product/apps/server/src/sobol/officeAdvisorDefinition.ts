import {createHash,createPublicKey,verify} from "node:crypto";
import {canonical} from "./orgTime.ts";
import {fail} from "./officeAuthority.ts";
import {reviewObjectBytes} from "./officeReviewObjects.ts";
import {isRecord} from "./intent.ts";

const prefix="sobol.definition.git.";
const invalid=():never=>fail("EVIDENCE_INVALID","The referenced advisor definition does not match its signed native object.");
function encoded(value:unknown,max:number){
  if(typeof value!=="string" || !value.length || value.length>max) return invalid();
  const raw=Buffer.from(value,"base64");
  if(raw.toString("base64")!==value)return invalid();
  return raw;
}

/** The owner pins the exact envelope. Its descriptive profile does not confer any capability. */
export function retainedAdvisorDefinition(ref:{id:string;digest:string}) {
  if(!ref.id.startsWith(prefix))return [];
  const oid=ref.id.slice(prefix.length);
  const bytes=reviewObjectBytes(oid,64*1024);
  if("sha256:"+createHash("sha256").update(bytes).digest("hex")!==ref.digest)return invalid();
  try {
    const value:unknown=JSON.parse(bytes.toString("utf8"));
    if(!isRecord(value)||Object.keys(value).sort().join(",")!=="body,signature,spki"||!isRecord(value.body)||
       value.body.schema!=="sobol.advisor-definition.v1"||value.body.role!=="advisor"||
       typeof value.body.authorityProfile!=="string"||!value.body.authorityProfile.trim())return invalid();
    const key=createPublicKey({format:"der",type:"spki",key:encoded(value.spki,512)});
    const signature=encoded(value.signature,128);
    if(key.asymmetricKeyType!=="ed25519"||signature.length!==64||
       !verify(null,Buffer.from(canonical(value.body)),key,signature))return invalid();
  } catch {return invalid();}
  return [{kind:"advisor-definition",oid}];
}
