import { officeReadTransaction } from "./officeReadTransaction.ts";
import type * as SqlClient from "effect/sql/SqlClient";
import * as Effect from "effect/Effect";
import * as Stream from "effect/Stream";
import type {OfficeCaller} from "./officeAuthority.ts";
import {execute} from "./orgRuntime.ts";
import {observeOfficeFrames,readOfficeFrame,type OfficeObserveInput} from "./officeStream.ts";

export type {OfficeObserveInput} from "./officeStream.ts";
export function officeObserve(sql:SqlClient.SqlClient,caller:OfficeCaller,input:OfficeObserveInput){
  const frames=observeOfficeFrames(input,(selector,start,cursor)=>
    Effect.runPromise(officeReadTransaction(sql,selector,execute(sql,readOfficeFrame(caller,selector,start,cursor)))));
  return Stream.fromAsyncIterable(frames,e=>e instanceof Error?e:new Error("Office stream unavailable"));
}
