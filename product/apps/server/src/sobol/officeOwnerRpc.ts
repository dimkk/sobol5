import { revokeDelegation } from "./officeOwnerRevocation.ts";
import { officeReadTransaction } from "./officeReadTransaction.ts";
import * as NodeSqliteClient from "@t3tools/shared/nodeSqliteClient";
import { grantLocalProducer } from "./officeOwnerAllowance.ts";
import { ServerConfig } from "../config.ts";
import { goalInput, goalIntent } from "./officeGoalInput.ts";
import { stageOfficeInput } from "./officeStageInput.ts";
import { localHarness } from "./officeRouting.ts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import { ProviderRegistry } from "../provider/ProviderRegistry.ts";
import { execute } from "./orgRuntime.ts";
import { officeRequest } from "./officeRuntime.ts";
import { notifyOfficeCommit } from "./officeSignal.ts";
import { firstFunding, ownerList, ownerOverview } from "./officeOwnerView.ts";
import { ownerProfileAction } from "./officeProfile.ts";

export function ownerRpc(sql:SqlClient.SqlClient,sessionId:string,kind:"query"|"mutation",
    payload:{readonly operation:string;readonly input:unknown}) {
  const {operation,input}=payload;
  return Effect.gen(function*(){
    if(kind==="query"&&operation==="owner.list")
      return yield* sql.withTransaction(execute(sql,ownerList(sessionId,input))).pipe(NodeSqliteClient.readOnly);
    if(kind==="query"&&operation==="owner.overview"){
      const cwd=yield* Effect.withFiber(f=>Effect.succeed(Context.getOrUndefined(f.context,ServerConfig)?.cwd));
      const providers=yield* Effect.withFiber(f=>Context.getOrUndefined(f.context,ProviderRegistry)?.getProviders??Effect.succeed([]));
      return yield* officeReadTransaction(sql,input,execute(sql,ownerOverview(sessionId,input,providers,Date.now(),
        localHarness(),cwd)));
    }
    if(kind==="mutation"&&operation==="owner.stage"){
      const command=yield* sql.withTransaction(execute(sql,goalInput(sessionId,input)));
      return yield* stageOfficeInput(sql,sessionId,command);
    }
    if(kind==="mutation"&&operation==="owner.profile"){
      const {intent,automatic}=yield* Effect.try(()=>ownerProfileAction(input));
      return yield* officeRequest(sql,{channel:"office",sessionId},"branch.configure",intent,{ownerProfile:true,automatic});
    }
    if(kind==="mutation"&&operation==="owner.goal"){
      const {intent,deadlineMs}=yield* Effect.try(()=>goalIntent(input));
      return yield* officeRequest(sql,{channel:"office",sessionId},"workOrder.create",intent,{ownerGoalDeadlineMs:deadlineMs});
    }
    if(kind==="mutation"&&operation==="owner.revoke")
      return yield* sql.withTransaction(execute(sql,revokeDelegation(sessionId,input))).pipe(Effect.tap(()=>Effect.sync(notifyOfficeCommit)));
    if(kind==="mutation"&&operation==="owner.allowance")
      return yield* sql.withTransaction(execute(sql,grantLocalProducer(sessionId,input))).pipe(Effect.tap(()=>Effect.sync(notifyOfficeCommit)));
    if(kind==="mutation"&&operation==="owner.fund")
      return yield* sql.withTransaction(execute(sql,firstFunding(sessionId,input))).pipe(Effect.tap(()=>Effect.sync(notifyOfficeCommit)));
    return yield* Effect.fail("INVALID_ARGUMENT");
  });
}
