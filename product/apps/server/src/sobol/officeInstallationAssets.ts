import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import { fail, identify, OfficeFault } from "./officeAuthority.ts";
import { officeHostIO } from "./officeHostIO.ts";
import { parseOfficeInputFiles } from "./officeInputFiles.ts";
import { storeOfficeInputs } from "./officeWorktree.ts";
import { execute } from "./orgRuntime.ts";

export function parseInstallationAssets(raw:Record<string,unknown>){
  if(raw.op!=="control.importAssets" || Object.keys(raw).sort().join(",")!=="files,op" ||
      !Array.isArray(raw.files) || !raw.files.length)fail("INVALID_ARGUMENT","A nonempty installation asset set is required.");
  return parseOfficeInputFiles(raw.files).files;
}

export function* installationAssetOwner(sessionId:string) {
  const actor=yield* identify({channel:"office",sessionId});
  if(!actor.owner)fail("FORBIDDEN","Installation asset import requires the owner.");
}

// Git is the existing immutable content store. No organization, branch, order, or execution is created.
export async function retainInstallationAssets(files:ReturnType<typeof parseInstallationAssets>,store?:string){
  const captured=await storeOfficeInputs(files,store);
  return {schemaVersion:"sobol.installation.assets.v1",tree:captured.tree,inputs:captured.results.map((f,i)=>({
    path:f.name,oid:f.oid,digest:files[i]!.digest,size:files[i]!.bytes.length,executable:files[i]!.executable}))};
}

export const importInstallationAssets=Effect.fn("importInstallationAssets")(function*(sql:SqlClient.SqlClient,sessionId:string,raw:Record<string,unknown>){
  yield* sql.withTransaction(execute(sql,installationAssetOwner(sessionId)));
  const files=yield* Effect.try({try:()=>parseInstallationAssets(raw),
    catch:e=>e instanceof OfficeFault?e:new OfficeFault("INVALID_ARGUMENT","Invalid installation assets.")});
  return yield* officeHostIO("retain immutable installation inputs",()=>retainInstallationAssets(files));
});
