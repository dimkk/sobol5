import * as NodeSqliteClient from "@t3tools/shared/nodeSqliteClient";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import { isRecord } from "./intent.ts";

// The native WAL pool can serve a projection unless a CLI write is waiting
// for publication. Test that condition inside the same snapshot as the read.
// On a pending publication, release the reader and run the complete program
// once on the canonical writer. No actor, grant, graph or cursor is cached.
export function officeReadTransaction<A, E, R>(
  sql: SqlClient.SqlClient,
  input: unknown,
  read: Effect.Effect<A, E, R>,
) {
  const branch = isRecord(input) && isRecord(input.scope) ? input.scope.branchId : null;
  if (typeof branch !== "string") return sql.withTransaction(read);
  return Effect.gen(function* () {
    const snapshot = yield* sql.withTransaction(
      Effect.gen(function* () {
        const pending = yield* sql`SELECT 1 FROM sobol_control_pending WHERE branch=${branch}`;
        if (pending.length) return null;
        return { value: yield* read };
      }),
    ).pipe(NodeSqliteClient.readOnly);
    if (snapshot === null) return yield* sql.withTransaction(read);
    return snapshot.value;
  });
}
