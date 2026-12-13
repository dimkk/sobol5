import assert from "node:assert/strict";
import { test } from "node:test";
import { randomUUID } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as SqlClient from "effect/sql/SqlClient";
import * as Stream from "effect/Stream";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import type { Receipt, SobolOutput } from "@t3tools/contracts/sobol-office";
import { orgSchema } from "./orgSchema.ts";
import { officeSchema } from "./officeSchema.ts";
import { officeBranchSchema } from "./officeBranchSchema.ts";
import { nativeHistorySchema } from "./officeNativeHistory.ts";
import { officeObserve, officeRequest } from "./officeRuntime.ts";
import { organizationCommand } from "./orgRuntime.ts";

test("Office snapshots and streams use committed WAL data during a write and publish a dirty native branch once", async () => {
  const dir = mkdtempSync(join(tmpdir(), "sobol-reader-"));
  const filename = join(dir, "test.sqlite");
  try {
    await Effect.runPromise(Effect.gen(function* () {
      const sql = yield* SqlClient.SqlClient;
      yield* sql`PRAGMA journal_mode=WAL`;
      for (const statement of [...orgSchema, ...officeSchema, ...officeBranchSchema, ...nativeHistorySchema])
        yield* sql.unsafe(statement);
      yield* sql`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT)`;
      yield* sql`INSERT INTO auth_sessions VALUES ('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL)`;
      yield* sql`CREATE TABLE sobol_host_retirements(branch TEXT PRIMARY KEY)`;
      const actor = {channel: "office" as const, sessionId: "owner"};
      const created = (yield* officeRequest(sql, actor, "organization.create", {
        requestId: randomUUID(), expected: {policyRevision:1},
        args: { name:"Research", initialState:"paused", advisorDefinitionRef:{id:"advisor-definition",digest:"sha256:"+"a".repeat(64)} },
      })) as Receipt;
      const scope = created.resultRef!.scope;
      const input = {scope, args:{}, readPoint:{mode:"live"}};
      const read = () => officeRequest(sql, actor, "capabilities.get", input).pipe(
        Effect.map(value => {
          const result = value as SobolOutput<"capabilities.get">;
          if ("error" in result) throw Error(result.error.code);
          return result;
        }),
      );
      const held = yield* Deferred.make<void>();
      const release = yield* Deferred.make<void>();
      const writer = yield* sql.withTransaction(Effect.gen(function* () {
        yield* sql`INSERT INTO sobol_host_retirements VALUES (${scope.branchId})`;
        yield* Deferred.succeed(held, undefined);
        yield* Deferred.await(release);
      })).pipe(Effect.forkChild);
      yield* Deferred.await(held);
      const during = yield* Effect.gen(function* () {
        const pages = yield* Effect.all(Array.from({length:5}, read), {concurrency: "unbounded"});
        const frame = yield* Stream.runHead(officeObserve(sql, actor, {scope,afterCommitSeq:0}));
        assert.ok(frame._tag==="Some" && frame.value.kind==="events");
        assert.equal(frame.value.deliveredThroughCommitSeq,created.commitSeq);
        return pages;
      }).pipe(Effect.timeout("10 seconds"), Effect.ensuring(Deferred.succeed(release, undefined)));
      for(const page of during) {
        assert.equal(page.readPoint.commitSeq,created.commitSeq);
        assert.ok(page.data.availableOperations.includes("scope.pause"));
      }
      yield* Fiber.join(writer);
      assert.ok(!(yield* read()).data.availableOperations.includes("scope.pause"));
      yield* organizationCommand(sql,{op:"pause",branch:scope.branchId,expected:created.branchRevision,
        root:null,scope:"subtree",request:randomUUID()});
      assert.equal((yield* sql`SELECT * FROM sobol_control_pending`).length,1);
      const published = yield* Effect.all([read(),read(),read()],{concurrency:"unbounded"});
      for(const page of published) assert.equal(page.readPoint.commitSeq,created.commitSeq+1);
      assert.equal((yield* sql`SELECT * FROM sobol_control_pending`).length,0);
      assert.equal((yield* sql`SELECT * FROM sobol_control_commits WHERE operation='native.observe'`).length,1);
      yield* sql`UPDATE auth_sessions SET revoked_at='2025-01-01'`;
      assert.ok(yield* Effect.isFailure(read()));
    }).pipe(Effect.scoped, Effect.provide(NodeSqlite.layer({filename,writerWorker:true,readerWorker:true}))));
  } finally {
    rmSync(dir, {recursive:true,force:true});
  }
});
