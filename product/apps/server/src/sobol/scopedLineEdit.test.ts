import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { DatabaseSync } from "node:sqlite";
import * as Effect from "effect/Effect";
import * as NodeSqliteClient from "@t3tools/shared/nodeSqliteClient";
import { admit, bindTurn } from "./admission.ts";
import { intent, setup, token, turn } from "./admissionTestFixture.ts";
import { digest } from "./intent.ts";
import { lineGrant, decodeLineFact } from "./scopedLineEdit.ts";
import migration from "../persistence/Migrations/134_SobolScopedLineEdit.ts";
import { verifyFile } from "./verifyHistory.ts";
import { replay } from "./semanticHistory.ts";

test("scope spends once, retains exact independently chosen source lines and rejects corrupted projections", async () => {
  const dir = mkdtempSync(join(tmpdir(), "sobol-line-scope-"));
  const db = join(dir, "state.sqlite");
  const oldLine = "const increment = 47;";
  const newLine = "const increment = Math.max(0, previous - delta);";
  const source = digest("  " + oldLine + "\n");
  const grant = lineGrant(source, oldLine);
  try {
    await Effect.runPromise(
      Effect.gen(function* () {
        const sql = yield* setup;
        yield* migration;
        const handle = (x: Record<string, unknown>) => admit(sql, "Bearer " + token, x);
        yield* sql.withTransaction(
          bindTurn(sql, { ...intent, allowedCommands: [grant] }, turn, 7),
        );
        const base = {
          workOrderId: intent.workOrderId,
          generation: 1,
          sessionID: turn.sessionID,
          tool: "replaceLine",
          invocationId: "edit-1",
          input: { oldLine, newLine },
        };
        for (const wrong of [
          { ...base, input: { oldLine: oldLine + "x", newLine } },
          { ...base, input: { oldLine, newLine: oldLine } },
          { ...base, input: { oldLine, newLine, path: "some-other-file" } },
          { ...base, input: { oldLine, newLine: "x".repeat(301) } },
          { ...base, input: { oldLine, newLine: "x\ny" } },
          { ...base, tool: "shell", input: { command: grant } },
        ])
          assert.ok(yield* Effect.isFailure(handle(wrong)));
        const accepted = yield* handle(base);
        assert.equal(accepted.allowed, true);
        assert.equal(
          "sourceDigest" in accepted && accepted.sourceDigest,
          source,
        );
        assert.equal(
          "editDigest" in accepted && accepted.editDigest,
          digest(
            JSON.stringify([
              "replaceLine",
              "app.mjs",
              source,
              oldLine,
              newLine,
            ]),
          ),
        );
        assert.ok(
          yield* Effect.isFailure(
            handle({
              ...base,
              invocationId: "edit-2",
              input: { oldLine, newLine: "another unique legitimate line" },
            }),
          ),
        );
        const [fact] = yield* sql<{
          body: string;
        }>`SELECT body FROM sobol_scoped_line_edits`;
        assert.equal(JSON.parse(fact!.body).newLine, newLine);
        assert.throws(() =>
          decodeLineFact({ ...JSON.parse(fact!.body), newLine: "tampered" }, [
            grant,
          ]),
        );
        assert.ok(
          yield* Effect.isFailure(sql`DELETE FROM sobol_scoped_line_edits`),
        );
        assert.ok(
          yield* Effect.isFailure(
            sql`INSERT OR REPLACE INTO sobol_scoped_line_edits SELECT * FROM sobol_scoped_line_edits`,
          ),
        );
        const rows =
          yield* sql<any>`SELECT * FROM orchestration_events WHERE aggregate_kind='sobol' ORDER BY stream_version`;
        const [head] = yield* sql<{
          id: string;
          head: number;
        }>`SELECT id,head FROM sobol_organization`;
        assert.equal(
          replay(rows, head!.id, head!.head).get(intent.workOrderId)?.lineEdits
            ?.size,
          1,
        );
        assert.throws(
          () => replay(rows.slice(0, -1), head!.id, head!.head - 1),
          /incomplete_scoped_edit/,
        );
        const forged = structuredClone(rows);
        const payload = JSON.parse(forged.at(-1).payload_json);
        payload.record.newLine = "forged by a writer";
        forged.at(-1).payload_json = JSON.stringify(payload);
        assert.throws(
          () => replay(forged, head!.id, head!.head),
          /line_edit_facts_differ/,
        );
      }).pipe(Effect.provide(NodeSqliteClient.layer({ filename: db }))),
    );
    assert.ok(verifyFile(db).tools >= 1);
    const damaged = new DatabaseSync(db);
    try {
      damaged.exec(
        "DROP TRIGGER sobol_line_fact_no_delete; DELETE FROM sobol_scoped_line_edits",
      );
    } finally {
      damaged.close();
    }
    assert.throws(() => verifyFile(db), /missing_scoped_edit_projection/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
