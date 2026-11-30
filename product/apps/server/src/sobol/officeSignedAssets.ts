// PNG checksums use the standard CRC-32 implemented by the native runtime.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import {crc32} from "node:zlib";
import {fail} from "./officeAuthority.ts";
import {isRecord} from "./intent.ts";
import {shaBytes} from "./reviewProof.ts";
import {reviewObjectBytes} from "./officeReviewObjects.ts";

export type RepairAsset={name:string;oid:string;mediaType:string};
function validPng(bytes:Buffer):boolean{
  if(bytes.length<57||!bytes.subarray(0,8).equals(Buffer.from("89504e470d0a1a0a","hex")))return false;
  let at=8,haveImage=false;
  while(at+12<=bytes.length){
    const len=bytes.readUInt32BE(at),kind=bytes.toString("ascii",at+4,at+8),end=at+12+len;
    if(end>bytes.length||crc32(bytes.subarray(at+4,end-4))!==bytes.readUInt32BE(end-4))return false;
    if(at===8 && (kind!=="IHDR"||len!==13||!bytes.readUInt32BE(at+8)||!bytes.readUInt32BE(at+12)))return false;
    if(kind==="IDAT"&&len)haveImage=true;
    if(kind==="IEND")return len===0&&haveImage&&end===bytes.length;
    at=end;
  }
  return false;
}
/** A screenshot is eligible only when its exact Git bytes and plain digest were signed. */
export function signedRepairImages(evidence:unknown):RepairAsset[]{
  if(!isRecord(evidence)||evidence.repair===undefined)return [];
  const repair=evidence.repair;
  if(!isRecord(repair)||!Array.isArray(repair.assets)||repair.assets.length<1||repair.assets.length>4)
    return fail("EVIDENCE_INVALID","Invalid signed repair attachment list.");
  const names=new Set<string>(),oids=new Set<string>();
  let total=0;
  return repair.assets.map(a=>{
    if(!isRecord(a)||typeof a.name!=="string"||!/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,87}\.png$/.test(a.name)||
      typeof a.oid!=="string"||a.mediaType!=="image/png"||typeof a.digest!=="string"||names.has(a.name)||oids.has(a.oid))
      return fail("EVIDENCE_INVALID","Invalid signed PNG attachment.");
    const bytes=reviewObjectBytes(a.oid,8*1024*1024);
    total+=bytes.length;
    if(total>12*1024*1024||a.digest!=="sha256:"+shaBytes(bytes)||!validPng(bytes))
      return fail("EVIDENCE_INVALID","The signed PNG bytes do not match the review.");
    names.add(a.name);oids.add(a.oid);
    return {name:a.name,oid:a.oid,mediaType:a.mediaType};
  });
}
