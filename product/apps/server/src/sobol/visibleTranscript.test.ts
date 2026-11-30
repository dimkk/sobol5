import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import * as Effect from "effect/Effect";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import visibleMigration from "../persistence/Migrations/130_SobolVisibleMessages.ts";
import { bindTurn } from "./admission.ts";
import { setup, intent, turn, token } from "./admissionTestFixture.ts";
import { orgSchema } from "./orgSchema.ts";
import { organizationCommand, portablePrompt } from "./orgRuntime.ts";
import { captureVisibleUpdate } from "./visibleTranscript.ts";

test("bound final visible records survive projection pruning, fork and a fresh Git closure", async () => {
  const tmp = mkdtempSync(join(tmpdir(), "sobol-transcript-"));
  const gitDir = join(tmp, "owner.git");
  execFileSync("git", ["init", "--quiet", "--bare", gitDir]);
  const previous = process.env.SOBOL_ORG_GIT_DIR;
  process.env.SOBOL_ORG_GIT_DIR = gitDir;
  try {
    await Effect.runPromise(
      Effect.gen(function* () {
        const sql = yield* setup;
        for (const statement of orgSchema) yield* sql.unsafe(statement);
        yield* visibleMigration;
        yield* sql`CREATE TABLE orchestration_v2_projection_turn_items(thread_id TEXT,run_id TEXT,node_id TEXT,provider_thread_id TEXT,status TEXT,type TEXT,payload_json TEXT)`;
        yield* sql`CREATE TABLE orchestration_v2_projection_messages(message_id TEXT PRIMARY KEY,thread_id TEXT,run_id TEXT,node_id TEXT,role TEXT,streaming INTEGER,created_at TEXT,updated_at TEXT,payload_json TEXT)`;
        yield* sql`UPDATE orchestration_v2_projection_runs SET payload_json=json_set(payload_json,'$.userMessageId','prompt','$.rootNodeId','root','$.modelSelection.model','sobol-fixture/inert')`;
        const command = (v: unknown) => organizationCommand(sql, v);
        yield* command({ op: "init", branch: "source" });
        const order = yield* command({
          op: "put",
          branch: "source",
          expected: 0,
          request: "create",
          entity: { key: "order", kind: "order", model: "inert", parent: null },
        });
        const grant = {
          ...intent,
          workOrderId: String(order.id),
          visibleTranscript: true as const,
        };
        const message = (
          id: string,
          text: string,
          options: {
            role?: string;
            run?: string | null;
            thread?: string;
            node?: string | null;
            streaming?: boolean;
            updatedAt?: string;
            extra?: Record<string, unknown>;
          } = {},
        ) =>
          Effect.gen(function* () {
            const role = options.role ?? "assistant",
              thread = options.thread ?? "thread",
              run = options.run === undefined ? "run" : options.run,
              node = options.node === undefined ? "root" : options.node;
            const m = {
              id,
              role,
              text,
              threadId: thread,
              runId: run,
              nodeId: node,
              streaming: options.streaming ?? false,
              updatedAt: options.updatedAt ?? "2026-01-02T03:04:05Z",
              createdAt: "2026-01-02T03:04:00Z",
              createdBy: role === "user" ? "user" : "agent",
              creationSource: role === "user" ? "web" : "provider",
              ...options.extra,
            };
            yield* sql`INSERT OR REPLACE INTO orchestration_v2_projection_messages VALUES(${id},${thread},${run},${node},${role},${m.streaming ? 1 : 0},${m.createdAt},${m.updatedAt},${JSON.stringify(m)})`;
            yield* captureVisibleUpdate(sql, thread, id);
          });
        yield* message("prompt", "Owner visible task", {
          role: "user",
          run: null,
          node: null,
        });
        yield* message("other-prompt", "Stranger runless content", {
          role: "user",
          run: null,
          node: null,
        });
        yield* sql.withTransaction(
          bindTurn(sql, grant, { ...turn, model: "sobol-fixture/inert" }, 1),
        );
        yield* message("answer", "DRAFT-STREAM", { streaming: true });
        yield* message("foreign", "OTHER-RUN", { run: "other-run" });
        yield* message("neighbor", "OTHER-THREAD", { thread: "inbox" });
        yield* message("subagent", "INTERNAL-CHILD", { node: "child" });
        yield* message("script", "SCRIPT-SOURCE", {
          extra: { workflowScript: true },
        });
        yield* message("system", "CONTROL-SOURCE", { role: "system" });
        yield* message("credential", "Bearer " + token);
        yield* message("bare", "test " + token);
        const long = "Archived visible output ".repeat(250);
        yield* message("answer", long, {
          extra: {
            context: { system: "PRIVATE ATTACHMENT" },
            attachments: [{ path: "SECRET-PATH" }],
          },
        });
        const view = () => command({ op: "view", branch: "source" });
        yield* message("per-item","Pinned OpenCode per-item text",{node:"native-item"});
        yield* sql`INSERT INTO orchestration_v2_projection_turn_items VALUES ('thread','run','native-item','wrong-native-thread','completed','assistant_message','{"messageId":"per-item"}')`;
        yield* captureVisibleUpdate(sql,"thread","per-item");
        const unproven=yield* view();
        assert.ok(!JSON.stringify(unproven.entities).includes("Pinned OpenCode per-item text"));
        yield* sql`INSERT INTO orchestration_v2_projection_turn_items VALUES ('thread','run','native-item','pt','completed','assistant_message','{"messageId":"per-item"}')`;
        yield* captureVisibleUpdate(sql,"thread","per-item");
        const before = yield* view();
        yield* message("answer", long);
        assert.equal((yield* view()).at, before.at);
        yield* message("answer", "Visible correction", {
          updatedAt: "2026-01-02T03:04:06Z",
        });
        const after = yield* view();
        yield* command({
          op: "put",
          branch: "source",
          expected: after.at,
          request: "obligation",
          entity: {
            key: "next",
            kind: "obligation",
            parent: "order",
            text: "Review remains due",
          },
        });
        const viewNow = yield* view();
        assert.ok(
          yield* Effect.isFailure(
            command({
              op: "put",
              branch: "source",
              expected: viewNow.at,
              request: "spoof",
              entity: {
                key: "m.forge",
                kind: "message",
                parent: "order",
                text: "fake",
              },
            }),
          ),
        );
        const generated = yield* command({
          op: "put",
          branch: "source",
          expected: viewNow.at,
          request: "manual",
          entity: {
            key: "manual",
            kind: "message",
            parent: "order",
            text: "FAKE PROMPT",
          },
        });
        const now = yield* command({
          op: "checkpoint",
          branch: "source",
          request: "point",
          root: "order",
        });
        yield* command({
          op: "fork",
          branch: "child",
          request: "fork",
          checkpoint: now.checkpoint,
        });
        yield* sql`DELETE FROM orchestration_v2_projection_messages`;
        const later = yield* command({ op: "view", branch: "child" });
        const nodes = later.entities as {
          id: string;
          origin: string;
          key: string;
          kind: string;
          text: string;
          state: string;
          refs: { oid: string; kind: string }[];
        }[];
        const retained = nodes.filter((e) => e.key.startsWith("m."));
        assert.equal(retained.length, 6);
        assert.equal(retained.filter((m) => m.state === "omitted").length, 2);
        assert.ok(retained.every((m) => m.origin !== m.id));
        const info = retained.map((e) => JSON.parse(e.text));
        const corrected = info.find((v) => v.inline === "Visible correction");
        const actual = retained.find(
          (e) =>
            JSON.parse(e.text).sha256 ===
            createHash("sha256").update(long).digest("hex"),
        );
        assert.ok(actual && actual.refs[0]);
        assert.equal(JSON.parse(actual.text).source, corrected.source);
        assert.equal(
          execFileSync(
            "git",
            ["--git-dir", gitDir, "cat-file", "blob", actual.refs[0].oid],
            { encoding: "utf8" },
          ),
          long,
        );
        assert.equal(
          execFileSync(
            "git",
            [
              "--git-dir",
              gitDir,
              "rev-parse",
              "refs/sobol/assets/" + actual.refs[0].oid,
            ],
            { encoding: "utf8" },
          ).trim(),
          actual.refs[0].oid,
        );
        assert.equal(
          info.filter((v) => v.omitted).every((v) => !v.inline && !v.sha256),
          true,
        );
        const history = JSON.stringify(nodes);
        for (const excluded of [
          "OTHER-RUN",
          "OTHER-THREAD",
          "INTERNAL-CHILD",
          "CONTROL-SOURCE",
          "PRIVATE ATTACHMENT",
          "DRAFT-STREAM",
          "Stranger runless content",
          "SCRIPT-SOURCE",
          "SECRET-PATH",
          token,
        ])
          assert.ok(!history.includes(excluded));
        assert.ok(history.includes("Review remains due"));
        const prompt = yield* portablePrompt(sql, grant);
        assert.ok(prompt.includes("Review remains due"));
        for (const excluded of [
          "FAKE PROMPT",
          "Archived visible output",
          "Visible correction",
          "visible-transcript",
          "Owner visible task",
        ])
          assert.ok(!prompt.includes(excluded));
        assert.ok(generated.at);
      }).pipe(
        Effect.provide(NodeSqlite.layer({ filename: join(tmp, "t3.db") })),
      ),
    );
  } finally {
    if (previous === undefined) delete process.env.SOBOL_ORG_GIT_DIR;
    else process.env.SOBOL_ORG_GIT_DIR = previous;
    rmSync(tmp, { recursive: true, force: true });
  }
});
