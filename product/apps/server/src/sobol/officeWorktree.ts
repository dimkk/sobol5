import { execFile } from "node:child_process";
import { lstat, mkdir, mkdtemp, readFile, realpath, rename, rm, writeFile } from "node:fs/promises";
import { dirname, isAbsolute, join, normalize } from "node:path";
import { promisify } from "node:util";
import { offlineGitEnv } from "./orgRestoreObjects.ts";

const git=promisify(execFile);
const options={env:offlineGitEnv(),timeout:30_000,maxBuffer:16*1024*1024};
async function ownedDirectory(path:string) {
  const st=await lstat(path);
  if(!st.isDirectory() || st.uid!==process.getuid?.() || (st.mode&0o077)!==0 || await realpath(path)!==path)
    throw Error("Untrusted native workspace directory");
}
async function gitAt(directory:string,args:string[]){
  return (await git("git",["-c","core.hooksPath=/dev/null","-C",directory,...args],options)).stdout.trimEnd();
}

/** Replays the immutable initial tree, never a sibling branch's working tree. */
export async function prepareOfficeWorktree(thread:string,tree:string|null,store=process.env.SOBOL_ORG_GIT_DIR) {
  if(!/^[a-f0-9-]{36}$/.test(thread)|| (tree!==null && !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(tree))
    || !store || !isAbsolute(store))throw Error("Invalid host workspace selection");
  await ownedDirectory(store);
  const parent=join(dirname(store),"work-orders"), path=join(parent,thread);
  await mkdir(parent,{recursive:true,mode:0o700});await ownedDirectory(parent);
  const marker=JSON.stringify({thread,tree});
  async function existing(){
    try{await ownedDirectory(path);}
    catch(error){if((error as NodeJS.ErrnoException).code==="ENOENT")return false;throw error;}
    if(await readFile(join(path,".git","sobol-origin"),"utf8")!==marker)throw Error("Native workspace provenance changed");
    return true;
  }
  if(await existing())return path;
  const stage=await mkdtemp(join(parent,".prepare-"));
  try{
    const format=await gitAt(store,["rev-parse","--show-object-format"]);
    if(format!=="sha1" && format!=="sha256")throw Error("Unsupported artifact object format");
    await gitAt(stage,["init","--quiet","--template=","--initial-branch=main","--object-format="+format]);
    await writeFile(join(stage,".git","objects","info","alternates"),join(store,"objects")+"\n",{mode:0o600,flag:"wx"});
    if(tree){
      if(await gitAt(store,["cat-file","-t",tree])!=="tree")throw Error("Native workspace needs a sealed tree");
      await gitAt(store,["fsck","--no-reflogs","--no-dangling","--strict",tree]);
      const listing=(await git("git",["-C",store,"ls-tree","-rz",tree],options)).stdout;
      for (const entry of listing.split("\0").filter(Boolean)){
        const tab=entry.indexOf("\t"), [mode,,oid]=entry.slice(0,tab).split(" "), name=entry.slice(tab+1);
        if(mode==="160000")throw Error("Native work order has an unresolved submodule");
        if(mode==="120000"){
          const target=await gitAt(store,["cat-file","blob",oid!]), resolved=normalize(join(dirname(name),target));
          if(!target || isAbsolute(target) || resolved===".." || resolved.startsWith("../"))
            throw Error("Native workspace link leaves its tree");
        }
      }
      await gitAt(stage,["read-tree","--reset","-u",tree]);
    }
    const actual=await gitAt(stage,["write-tree"]);
    if(tree!==null && actual!==tree)throw Error("Materialized native workspace tree changed");
    const commit=await gitAt(stage,["-c","user.name=Sobol","-c","user.email=sobol@localhost","commit-tree",actual,"-m","Initial work-order workspace"]);
    await gitAt(stage,["update-ref","HEAD",commit]);
    await writeFile(join(stage,".git","sobol-origin"),marker,{mode:0o600,flag:"wx"});
    try{await rename(stage,path);}
    catch(error){if(!(await existing()))throw error;}
    return path;
  }finally{await rm(stage,{recursive:true,force:true});}
}
