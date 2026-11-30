import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import { storeOfficeInputs } from "./officeWorktree.ts";
import { execute } from "./orgRuntime.ts";
import { notifyOfficeCommit } from "./officeSignal.ts";
import { commitStageInput, parseStageInput, inputPermission } from "./officeInputProgram.ts";

export function stageOfficeInput(sql:SqlClient.SqlClient,session:string,raw:unknown){
  return Effect.gen(function*(){
    const cmd=yield* Effect.try(()=>parseStageInput(raw));
    const initial=yield* sql.withTransaction(execute(sql,inputPermission(session,cmd)));
    if(initial.prior)return initial.prior;
    const snapshot=yield* Effect.tryPromise(()=>storeOfficeInputs(cmd.files));
    return yield* sql.withTransaction(execute(sql,commitStageInput(session,cmd,snapshot)));
  }).pipe(Effect.tap(()=>Effect.sync(notifyOfficeCommit)));
}
