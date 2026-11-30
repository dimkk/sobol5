// The standalone transfer verifier launches the bounded Python receiver against the supplied Git store.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import {execFile} from "node:child_process";
// The same native verifier stages and atomically checks real on-disk closure bytes in offline runs.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import {lstat,mkdtemp,readFile,rm,writeFile} from "node:fs/promises";
// @effect-diagnostics-next-line nodeBuiltinImport:off
import {isAbsolute,join} from "node:path";
import {promisify} from "node:util";
import {OfficeFault} from "./officeAuthority.ts";
import {requirePortable} from "./officeBranches.ts";
import {checkRestoreObjects,offlineGitEnv} from "./orgRestoreObjects.ts";
import {parsedSnapshot} from "./orgTime.ts";
import type {TransferOrigin,TransferPlan,TransferProof} from "./officePortable.ts";

const run=promisify(execFile);
const limit=32*1024*1024;
export async function verifyTransfer(plan:TransferPlan):Promise<TransferProof> {
  const tool=process.env.SOBOL_OFFICE_PORTABLE, store=process.env.SOBOL_OFFICE_MANIFEST_DIR, git=process.env.SOBOL_ORG_GIT_DIR;
  if (!tool || !store || !git || ![tool,store,git].every(isAbsolute))
    return {kind:"denied",code:"UNSUPPORTED_CAPABILITY",detail:"The installation has no portable asset store."};
  let stage:string|undefined;
  try {
    const [dir,script]=await Promise.all([lstat(store),lstat(tool)]);
    if (!dir.isDirectory() || dir.uid!==process.getuid?.() || (dir.mode&0o077)!==0 ||
        !script.isFile() || (script.mode&0o022)!==0 || (script.uid!==0 && script.uid!==process.getuid?.()))
      throw new Error("invalid portable host configuration");
    stage=await mkdtemp(join(store,"operation-"));
    const file=join(stage,"snapshot.json");
    let args:string[];
    if (plan.kind==="export") {
      const raw=JSON.stringify(plan.snapshot);
      if (Buffer.byteLength(raw)>limit) throw new Error("oversized checkpoint");
      await writeFile(file,raw,{mode:0o600,flag:"wx"});
      args=["store-export",file,git,store,JSON.stringify(plan.origin)];
    } else {
      args=["store-open",plan.digest.slice(7),git,store,file];
      if (!plan.local) args.push("--received-scope",JSON.stringify(plan.scope));
    }
    const {stdout}=await run("python3",["-I",tool,...args],{env:offlineGitEnv(),timeout:180_000,maxBuffer:4096});
    const receipt=JSON.parse(stdout) as {bundleSha256:string;checkpointDigest:string;officeOrigin?:TransferOrigin};
    if (!/^[0-9a-f]{64}$/.test(receipt.bundleSha256) || !/^[0-9a-f]{64}$/.test(receipt.checkpointDigest))
      throw new Error("invalid portable proof");
    const digest="sha256:"+receipt.bundleSha256;
    if (plan.kind==="export") {
      if (receipt.checkpointDigest!==plan.nativeDigest) throw new Error("checkpoint changed");
      return {kind:"export",nativeDigest:plan.nativeDigest,digest};
    }
    if (digest!==plan.digest || (await lstat(file)).size>limit) throw new Error("manifest changed");
    const snapshot=parsedSnapshot(JSON.parse(await readFile(file,"utf8")));
    if (!receipt.officeOrigin || snapshot.digest!==receipt.checkpointDigest) throw new Error("checkpoint mismatch");
    await checkRestoreObjects({op:"restore",snapshot});
    requirePortable(snapshot.entities,new Set(snapshot.entities.flatMap(e=>e.refs.map(r=>r.kind+"/"+r.oid))));
    return {kind:"restore",digest,scope:plan.scope,origin:receipt.officeOrigin,snapshot};
  } catch (error) {
    if (error instanceof OfficeFault) return {kind:"denied",code:error.code,detail:error.message};
    return plan.kind==="export"
      ? {kind:"denied",code:"ASSET_CLOSURE_INCOMPLETE",detail:"The portable closure could not be published."}
      : {kind:"denied",code:"MANIFEST_INVALID",detail:"No matching verified manifest is available."};
  } finally {
    if (stage) await rm(stage,{recursive:true,force:true});
  }
}
