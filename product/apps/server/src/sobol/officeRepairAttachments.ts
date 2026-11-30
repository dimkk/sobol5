// @effect-diagnostics-next-line nodeBuiltinImport:off -- The receiving host verifies the actual Git object store by invoking the installed Git binary.
import { execFile } from "node:child_process";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- Verify immutable Git object payloads with their repository hash format.
import { createHash, randomUUID } from "node:crypto";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- The native T3 attachment store needs link-if-absent publication with byte-identical retry checks.
import { link, mkdir, readFile, unlink, writeFile } from "node:fs/promises";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- This standalone Git verifier builds native paths outside the application runtime.
import { basename, dirname, isAbsolute, join } from "node:path";
import { promisify } from "node:util";
import type { ChatAttachment } from "@t3tools/contracts";
import { chatAttachmentStableKey, createDeterministicAttachmentId, resolveAttachmentPath } from "../attachmentStore.ts";
import { offlineGitEnv } from "./orgRestoreObjects.ts";

const git=promisify(execFile);
type Asset={name:string;oid:string;mediaType:string};
export async function prepareRepairAttachments(thread:string,message:string,assets:readonly Asset[],attachmentsDir:string):Promise<ChatAttachment[]>{
  const store=process.env.SOBOL_ORG_GIT_DIR;
  if(!store||!isAbsolute(store)||!isAbsolute(attachmentsDir))throw Error("Missing native attachment store");
  const out:ChatAttachment[]=[];
  for(const [index,asset] of assets.entries()){
    if(!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(asset.oid) || !asset.name || asset.name!==basename(asset.name) ||
      !["image/png","application/json"].includes(asset.mediaType))throw Error("Invalid signed native attachment");
    const limit=asset.mediaType==="image/png"?10*1024*1024:65536;
    const raw=await git("git",["--git-dir",store,"cat-file","blob",asset.oid],{env:offlineGitEnv(),encoding:"buffer",timeout:10000,maxBuffer:limit+1});
    const bytes=raw.stdout;
    const oid=createHash(asset.oid.length===40?"sha1":"sha256").update("blob "+bytes.length+"\0").update(bytes).digest("hex");
    if(!bytes.length||bytes.length>limit||oid!==asset.oid)throw Error("Signed native attachment bytes changed");
    if(asset.mediaType==="image/png" && !bytes.subarray(0,8).equals(Buffer.from("89504e470d0a1a0a","hex")))
      throw Error("Signed native attachment is not PNG");
    const id=createDeterministicAttachmentId(thread,chatAttachmentStableKey(message,index,bytes));
    if(!id)throw Error("Invalid T3 attachment identity");
    const attachment:ChatAttachment={type:asset.mediaType==="image/png"?"image":"file",id,name:asset.name,mimeType:asset.mediaType,sizeBytes:bytes.length};
    const destination=resolveAttachmentPath({attachmentsDir,attachment});
    if(!destination)throw Error("T3 refused attachment path");
    await mkdir(dirname(destination),{recursive:true,mode:0o700});
    const stage=join(dirname(destination),".sobol-upload-"+randomUUID());
    try{
      await writeFile(stage,bytes,{mode:0o600,flag:"wx"});
      try{await link(stage,destination);}
      catch(error){if((error as NodeJS.ErrnoException).code!=="EEXIST"||!(await readFile(destination)).equals(bytes))throw error;}
    }finally{await unlink(stage).catch(()=>{});}
    out.push(attachment);
  }
  return out;
}
