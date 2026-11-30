// The synchronous SQLite review reads exact Git object bytes before committing its evidence.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { execFileSync } from "node:child_process";
// Git repositories use native SHA-1 or SHA-256 object identifiers over the Git blob header.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { createHash } from "node:crypto";
// Reject relative Git object-store roots inside the synchronous evidence reader.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { isAbsolute } from "node:path";
import { offlineGitEnv } from "./orgRestoreObjects.ts";
import { fail } from "./officeAuthority.ts";

type ObjectInfo = { digest:string; sizeBytes:number };
const observed = new Map<string,ObjectInfo>();

/** Read the bounded blob used by both an immutable descriptor and a native attachment. */
export function reviewObjectBytes(oid:string,limit:number):Buffer {
  const dir=process.env.SOBOL_ORG_GIT_DIR;
  if(!dir||!isAbsolute(dir)||!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(oid))
    return fail("EVIDENCE_INVALID","Pinned native object store or identity is unavailable.");
  try{
    const read=(args:string[],maxBuffer:number)=>execFileSync("git",["--git-dir",dir,"cat-file",...args],{
      env:offlineGitEnv(),timeout:10000,maxBuffer,stdio:["ignore","pipe","pipe"],
    });
    const size=Number(read(["-s",oid],512).toString().trim());
    if(!Number.isSafeInteger(size)||size<0||size>limit)throw Error("size");
    const bytes=read(["blob",oid],size+1024);
    const actual=createHash(oid.length===40?"sha1":"sha256").update("blob "+size+"\0").update(bytes).digest("hex");
    if(bytes.length!==size || actual!==oid)throw Error("object");
    return bytes;
  }catch{return fail("EVIDENCE_INVALID","Pinned native blob bytes are unavailable.");}
}

export function reviewObject(oid:string,limit:number,fresh=false):ObjectInfo{
  const key=JSON.stringify([process.env.SOBOL_ORG_GIT_DIR,oid]),prior=observed.get(key);
  if(!fresh&&prior&&prior.sizeBytes<=limit)return prior;
  const bytes=reviewObjectBytes(oid,limit),info={digest:"sha256:"+createHash("sha256").update(bytes).digest("hex"),sizeBytes:bytes.length};
  if(observed.size>=1024)observed.delete(observed.keys().next().value!);
  observed.set(key,info);return info;
}
