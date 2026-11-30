// @effect-diagnostics-next-line nodeBuiltinImport:off -- Verify immutable Git object payloads with their repository hash format.
import { createHash } from "node:crypto";
import type { ReviewerContext } from "./officeActivation.ts";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- Host-side object capture requires kernel O_NOFOLLOW and independent descriptor identity checks.
import { constants } from "node:fs";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- The receiving host verifies the actual Git object store by invoking the installed Git binary.
import { execFile, spawn } from "node:child_process";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- Host-side object capture requires kernel O_NOFOLLOW and independent descriptor identity checks.
import { open, readdir, readlink, lstat, mkdir, mkdtemp, readFile, realpath, rename, rm, writeFile } from "node:fs/promises";
// @effect-diagnostics-next-line nodeBuiltinImport:off -- This standalone Git verifier builds native paths outside the application runtime.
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

export type SealedOrderTree={tree:string;results:{name:string;oid:string}[]};
async function writeObject(store:string,args:string[],input:Buffer|number){
  return new Promise<string>((resolve,reject)=>{
    const child=spawn("git",["--git-dir",store,"-c","core.hooksPath=/dev/null",...args],{
      env:options.env,timeout:120000,stdio:[typeof input==="number"?input:"pipe","pipe","ignore"],
    });
    let output="";
    child.stdout?.setEncoding("utf8");child.stdout?.on("data",data=>{output+=data;});
    child.once("error",reject);child.once("close",code=>{
      const oid=output.trim();
      if(code===0 && /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(oid))resolve(oid);
      else reject(Error("Could not retain native workspace object"));
    });
    if(Buffer.isBuffer(input)){child.stdin?.on("error",()=>{});child.stdin?.end(input);}
  });
}
async function scanTree(path:string,store:string):Promise<SealedOrderTree>{
  const results:SealedOrderTree["results"]=[];
  async function directory(path:string,prefix:string):Promise<string>{
    const dir=await open(path,constants.O_RDONLY|constants.O_DIRECTORY|constants.O_NOFOLLOW);
    try{
      const pinned="/proc/self/fd/"+dir.fd;
      const entries=await readdir(pinned,{encoding:"buffer"});
      const tree:Buffer[]=[];
      for(const raw of entries.sort(Buffer.compare)){
        const name=raw.toString("utf8");
        if(!raw.equals(Buffer.from(name)))throw Error("Workspace path is not UTF-8");
        if(name===".git" && prefix==="")continue;
        if(name.toLowerCase()===".git")throw Error("Nested Git metadata cannot be frozen");
        const child=join(pinned,name),relative=prefix?prefix+"/"+name:name;
        const stat=await lstat(child), type=stat.isDirectory()?"tree":"blob";
        let mode:string,oid:string;
        if(stat.isDirectory()){
          mode="040000";oid=await directory(child,relative);
        }else if(stat.isSymbolicLink()){
          const target=await readlink(child), resolved=normalize(join(dirname(relative),target));
          if(isAbsolute(target)||resolved===".."||resolved.startsWith("../"))throw Error("Workspace link leaves its tree");
          mode="120000";oid=await writeObject(store,["hash-object","-w","--stdin","--no-filters"],Buffer.from(target));
        }else if(stat.isFile()){
          const file=await open(child,constants.O_RDONLY|constants.O_NOFOLLOW);
          try{
            const before=await file.stat({bigint:true});
            if(!before.isFile()||before.nlink!==1n)throw Error("Unsupported native workspace file");
            mode=(before.mode&0o111n)!==0n?"100755":"100644";
            oid=await writeObject(store,["hash-object","-w","--stdin","--no-filters"],file.fd);
            const after=await file.stat({bigint:true});
            if(after.size!==before.size||after.mtimeNs!==before.mtimeNs||after.ctimeNs!==before.ctimeNs)
              throw Error("Native workspace changed during observation");
          }finally{await file.close();}
          if(relative.startsWith("results/"))results.push({name:relative,oid});
        }else throw Error("Unsupported native workspace node");
        tree.push(Buffer.from(mode+" "+type+" "+oid+"\t"+name+"\0"));
      }
      return await writeObject(store,["mktree","-z"],Buffer.concat(tree));
    }finally{await dir.close();}
  }
  return {tree:await directory(path,""),results};
}
export async function sealOfficeWorktree(thread:string,origin:string|null,store=process.env.SOBOL_ORG_GIT_DIR):Promise<SealedOrderTree>{
  if(!store||!isAbsolute(store)||!/^[a-f0-9-]{36}$/.test(thread))throw Error("Invalid native workspace");
  await ownedDirectory(store);
  const path=join(dirname(store),"work-orders",thread);await ownedDirectory(path);
  if(await readFile(join(path,".git","sobol-origin"),"utf8")!==JSON.stringify({thread,tree:origin}))throw Error("Workspace provenance changed");
  const first=await scanTree(path,store),second=await scanTree(path,store);
  if(first.tree!==second.tree)throw Error("Native workspace changed between observation passes");
  const ref="refs/sobol/assets/"+second.tree;
  await gitAt(store,["update-ref",ref,second.tree]);
  if(origin){
    const diff=await git("git",["-C",store,"diff-tree","--no-renames","--name-only","--diff-filter=AMT","-r","-z",origin,second.tree,"--","results/"],options);
    const changed=new Set(diff.stdout.split("\0").filter(Boolean));
    return {tree:second.tree,results:second.results.filter(item=>changed.has(item.name))};
  }
  return second;
}

export async function storeOfficeInputs(files:readonly {path:string;bytes:Buffer;executable:boolean}[],store=process.env.SOBOL_ORG_GIT_DIR){
  if(!store||!isAbsolute(store))throw Error("Missing installation Git store");
  await ownedDirectory(store);
  type Entry={name:string;mode:string;type:"tree"|"blob";oid:string};
  const folders=new Map<string,Entry[]>([["",[]]]),assets:{name:string;oid:string}[]=[];
  for(const file of files){
    const parts=file.path.split("/"),name=parts.pop()!,parent=parts.join("/");
    if(!name||parts.concat(name).some(part=>!part||part==="."||part===".."||part.toLowerCase()===".git"))throw Error("Invalid input path");
    for(let i=1;i<=parts.length;i++){const path=parts.slice(0,i).join("/");if(!folders.has(path))folders.set(path,[]);}
    const oid=await writeObject(store,["hash-object","-w","--stdin","--no-filters"],file.bytes);
    folders.get(parent)!.push({name,mode:file.executable?"100755":"100644",type:"blob",oid});
    assets.push({name:file.path,oid});
  }
  let tree="";
  for(const path of [...folders.keys()].sort((a,b)=>b.length-a.length)){
    const entries=folders.get(path)!;
    if(new Set(entries.map(e=>e.name)).size!==entries.length)throw Error("Conflicting input paths");
    tree=await writeObject(store,["mktree","-z"],Buffer.concat(entries.map(e=>Buffer.from(e.mode+" "+e.type+" "+e.oid+"\t"+e.name+"\0"))));
    if(path){const parts=path.split("/"),name=parts.pop()!;folders.get(parts.join("/"))!.push({name,mode:"040000",type:"tree",oid:tree});}
  }
  await gitAt(store,["update-ref","refs/sobol/assets/"+tree,tree]);
  return {tree,results:assets};
}

export async function prepareReviewerTree(context:ReviewerContext,base:string|null,store=process.env.SOBOL_ORG_GIT_DIR){
  if(!store || !isAbsolute(store))throw Error("Missing independent review Git store");
  await ownedDirectory(store);
  async function pinned(oid:string,digest:string){
    if(!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(oid))throw Error("Invalid independent review Git object");
    const {stdout:bytes}=await git("git",["--git-dir",store!,"cat-file","blob",oid],{env:options.env,encoding:"buffer",maxBuffer:12*1024*1024,timeout:30000});
    if("sha256:"+createHash("sha256").update(bytes).digest("hex")!==digest)throw Error("Independent review input bytes changed");
    return bytes;
  }
  const receipt=await storeOfficeInputs([
    {path:"review/input/"+context.input.path,bytes:await pinned(context.input.oid,context.input.digest),executable:false},
    {path:"review/artifact/"+context.artifact.name,bytes:await pinned(context.artifact.oid,context.artifact.digest),executable:false},
    {path:"review/criteria.json",bytes:Buffer.from(context.criteria.body),executable:false},
    {path:"review/plan.json",bytes:Buffer.from(JSON.stringify(context.plan)),executable:false},
  ],store);
  if(!base)return receipt.tree;
  if(!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(base))throw Error("Invalid reviewer starting tree");
  const listing=async(oid:string)=>(await git("git",["-C",store!,"ls-tree","-z",oid],{...options,encoding:"buffer"})).stdout;
  const original=await listing(base);
  if(original.toString("utf8").split("\0").some(line=>line.endsWith("\treview")))throw Error("Existing workspace contains the reserved reviewer bundle path");
  const combined=await writeObject(store,["mktree","-z"],Buffer.concat([original,await listing(receipt.tree)]));
  await gitAt(store,["update-ref","refs/sobol/assets/"+combined,combined]);
  return combined;
}
