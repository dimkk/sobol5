import type * as SqlClient from "effect/sql/SqlClient";
import * as Effect from "effect/Effect";
import * as Stream from "effect/Stream";
import type {OfficeCaller} from "./officeAuthority.ts";
import {execute} from "./orgRuntime.ts";
import {observeOfficeFrames,readOfficeFrame,type OfficeObserveInput} from "./officeStream.ts";

export type {OfficeObserveInput} from "./officeStream.ts";
// Native commits wake this listener immediately. The fallback poll detects writes
// from other processes through the same durable SQLite journal.
async function waitForPoll(signal:AbortSignal): Promise<void> {
  try {
    await Effect.runPromise(Effect.sleep(250), {signal});
  } catch (error) {
    if (!signal.aborted) throw error;
  }
}
export function officeObserve(sql:SqlClient.SqlClient,caller:OfficeCaller,input:OfficeObserveInput){
  const frames=observeOfficeFrames(input,(selector,start,cursor)=>
    Effect.runPromise(sql.withTransaction(execute(sql,readOfficeFrame(caller,selector,start,cursor)))),waitForPoll);
  return Stream.fromAsyncIterable(frames,e=>e instanceof Error?e:new Error("Office stream unavailable"));
}
