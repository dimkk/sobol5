import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import { OfficeFault } from "./officeAuthority.ts";
import { officeHostIO } from "./officeHostIO.ts";
import { commitStageInput, inputPermission, parseStageInput } from "./officeInputProgram.ts";
import { notifyOfficeCommit } from "./officeSignal.ts";
import { storeOfficeInputs } from "./officeWorktree.ts";
import { execute } from "./orgRuntime.ts";

export const stageOfficeInput = Effect.fn("stageOfficeInput")(function*(sql:SqlClient.SqlClient,session:string,raw:unknown){
  const cmd=yield* Effect.try({
    try:()=>parseStageInput(raw),
    catch:cause=>cause instanceof OfficeFault?cause:new OfficeFault("INVALID_ARGUMENT","The scoped input import is malformed."),
  });
  const initial=yield* sql.withTransaction(execute(sql,inputPermission(session,cmd)));
  if(initial.prior)return initial.prior;
  const snapshot=yield* officeHostIO("store scoped input files",()=>storeOfficeInputs(cmd.files));
  return yield* sql.withTransaction(execute(sql,commitStageInput(session,cmd,snapshot)));
},Effect.tap(()=>Effect.sync(notifyOfficeCommit)));
