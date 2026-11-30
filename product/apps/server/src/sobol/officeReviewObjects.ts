import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { isAbsolute } from "node:path";
import { offlineGitEnv } from "./orgRestoreObjects.ts";
import { fail } from "./officeAuthority.ts";

type ObjectInfo = { digest:string; sizeBytes:number };
const observed = new Map<string,ObjectInfo>();

/** Content addresses and sizes refer to blob bytes, never to the enclosing Git object ID. */
export function reviewObject(oid:string,limit:number,fresh=false):ObjectInfo {
  const dir=process.env.SOBOL_ORG_GIT_DIR;
  if (!dir || !isAbsolute(dir) || !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(oid))
    return fail("EVIDENCE_INVALID","Pinned native object store or identity is unavailable.");
  const key=JSON.stringify([dir,oid]);
  const prior=observed.get(key);
  if(!fresh && prior && prior.sizeBytes<=limit) return prior;
  try {
    const read=(args:string[],maxBuffer:number)=>execFileSync("git",["--git-dir",dir,"cat-file",...args],{
      env:offlineGitEnv(),timeout:10000,maxBuffer,stdio:["ignore","pipe","pipe"],
    });
    const size=Number(read(["-s",oid],512).toString().trim());
    if(!Number.isSafeInteger(size)||size<0||size>limit)throw Error("size");
    const bytes=read(["blob",oid],size+1024);
    const gitHash=createHash(oid.length===40?"sha1":"sha256").update("blob "+size+"\0").update(bytes).digest("hex");
    if(bytes.length!==size || gitHash!==oid)throw Error("object");
    const info={digest:"sha256:"+createHash("sha256").update(bytes).digest("hex"),sizeBytes:size};
    if(observed.size>=1024)observed.delete(observed.keys().next().value!);
    observed.set(key,info);
    return info;
  }catch{return fail("EVIDENCE_INVALID","Pinned native blob bytes are unavailable.");}
}
