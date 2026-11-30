import {createHash} from "node:crypto";
import {fail} from "./officeAuthority.ts";

export function parseOfficeInputFiles(items:unknown[]) {
  if(items.length>256)fail("INVALID_ARGUMENT","At most 256 files can be imported.");
  const exact=(x:unknown,keys:string[]):x is Record<string,unknown>=>typeof x==="object" && x!==null &&
    !Array.isArray(x) && Object.keys(x).length===keys.length && keys.every(k=>Object.hasOwn(x,k));
  const files=items.map(item=>{
    if(!exact(item,["path","contentBase64","executable"]) || typeof item.path!=="string" || item.path.length>1024 ||
      item.path.split("/").some(p=>!p||p==="."||p===".."||p.toLowerCase()===".git"||/[\x00-\x1f\\]/.test(p)) ||
      typeof item.executable!=="boolean" || typeof item.contentBase64!=="string")fail("INVALID_ARGUMENT","Invalid native input file.");
    const bytes=Buffer.from(item.contentBase64,"base64");
    if(bytes.toString("base64")!==item.contentBase64)fail("INVALID_ARGUMENT","Input bytes must be canonical base64.");
    return {path:item.path,bytes,executable:item.executable,digest:"sha256:"+createHash("sha256").update(bytes).digest("hex")};
  }).sort((a,b)=>Buffer.compare(Buffer.from(a.path),Buffer.from(b.path)));
  const paths=new Set(files.map(f=>f.path));
  if(paths.size!==files.length||files.some(f=>f.path.split("/").slice(0,-1).some((_,i,ps)=>paths.has(ps.slice(0,i+1).join("/")))))
    fail("INVALID_ARGUMENT","Input paths collide.");
  return {files,paths};
}
