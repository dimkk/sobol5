import {fail} from "./officeAuthority.ts";
import {isRecord} from "./intent.ts";

export type WorkerPreview={runtime:"node";entry:string;args:string[];url:string};

export function workerPreview(raw:unknown, paths:Set<string>):WorkerPreview {
  if(!isRecord(raw) || Object.keys(raw).length!==4 || raw.runtime!=="node" || typeof raw.entry!=="string" ||
     !paths.has(raw.entry) || !Array.isArray(raw.args) || raw.args.length>16 ||
     !raw.args.every((a):a is string=>typeof a==="string" && a.length<=256 && !a.includes("\0")) ||
     typeof raw.url!=="string" || raw.url.length>1024) return fail("INVALID_ARGUMENT","Invalid worker preview.");
  let url:URL;
  try{url=new URL(raw.url);}catch{return fail("INVALID_ARGUMENT","Invalid worker preview URL.");}
  if(url.href!==raw.url || url.protocol!=="http:" || url.hostname!=="127.0.0.1" || Number(url.port)<1024 ||
     !url.port || url.username || url.password || url.search || url.hash)
    return fail("INVALID_ARGUMENT","Preview must use the worker's numeric loopback and an explicit port.");
  return {runtime:"node",entry:raw.entry,args:raw.args,url:raw.url};
}
