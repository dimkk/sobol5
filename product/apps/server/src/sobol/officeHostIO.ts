import * as Effect from "effect/Effect";
import * as Schema from "effect/Schema";

export class OfficeHostIOError extends Schema.TaggedError<OfficeHostIOError, { readonly brand: unique symbol }>()("OfficeHostIOError", {
  operation: Schema.String,
  cause: Schema.Defect(),
}) {}

export const officeHostIO = <A>(operation: string, run: () => Promise<A>) =>
  Effect.tryPromise({ try: run, catch: cause => new OfficeHostIOError({ operation, cause }) });
