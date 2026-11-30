import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { fieldsV1, replay, type SemanticRow } from "../../sobol/semanticHistory.ts";

// SQL identifiers here come exclusively from the fixed v1 schema, never from an event or user input.
const record = (kind: keyof typeof fieldsV1, alias: string) =>
  `json_object(${fieldsV1[kind].map((field) => `'${field}',${alias}.${field}`).join(",")})`;
const columns = `(event_id,aggregate_kind,stream_id,stream_version,event_type,occurred_at,command_id,
  causation_event_id,correlation_id,actor_kind,payload_json,metadata_json,application_event_version)`;

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  const orphans = yield* sql`SELECT 1 FROM sobol_model_attempts a LEFT JOIN sobol_bindings b
    ON a.work_order_id=b.work_order_id AND a.generation=b.generation AND a.session_id=b.native_session_id
    WHERE b.command_id IS NULL LIMIT 1`;
  const staleTools = yield* sql`SELECT 1 FROM sobol_tool_reservations t LEFT JOIN sobol_bindings b
    ON t.work_order_id=b.work_order_id AND t.generation=b.generation WHERE b.command_id IS NULL LIMIT 1`;
  if (orphans.length || staleTools.length)
    return yield* Effect.fail(new Error("unbound_a1_history"));
  yield* sql`CREATE TABLE sobol_organization (singleton INTEGER PRIMARY KEY CHECK(singleton=1),
      id TEXT NOT NULL UNIQUE, head INTEGER NOT NULL CHECK(head >= 0)) STRICT`;
  yield* sql`INSERT INTO sobol_organization VALUES (1, 'org_'||lower(hex(randomblob(16))), 0)`;
  yield* sql`ALTER TABLE sobol_bindings ADD COLUMN semantic_revision INTEGER NOT NULL DEFAULT 0`;
  // A native thread purge or a future overly broad maintenance DELETE must not erase retained facts.
  yield* sql`CREATE TRIGGER sobol_facts_no_delete BEFORE DELETE ON orchestration_events
    WHEN OLD.aggregate_kind='sobol' BEGIN SELECT RAISE(ABORT,'retained_sobol_fact'); END`;
  yield* sql`CREATE TRIGGER sobol_facts_no_rewrite BEFORE UPDATE ON orchestration_events
    WHEN OLD.aggregate_kind='sobol' OR NEW.aggregate_kind='sobol' BEGIN SELECT RAISE(ABORT,'immutable_sobol_fact'); END`;
  // SQLite REPLACE can remove a conflicting row without invoking delete triggers.
  yield* sql`CREATE TRIGGER sobol_no_replacing_fact BEFORE INSERT ON orchestration_events
    WHEN EXISTS (SELECT 1 FROM orchestration_events WHERE event_id=NEW.event_id AND aggregate_kind='sobol')
      OR (NEW.sequence > 0 AND EXISTS (SELECT 1 FROM orchestration_events WHERE sequence=NEW.sequence AND aggregate_kind='sobol'))
      OR (NEW.aggregate_kind='sobol' AND EXISTS (SELECT 1 FROM orchestration_events WHERE aggregate_kind='sobol' AND stream_id=NEW.stream_id AND stream_version=NEW.stream_version))
    BEGIN SELECT RAISE(ABORT,'immutable_sobol_fact'); END`;
  yield* sql`CREATE TRIGGER sobol_facts_check BEFORE INSERT ON orchestration_events WHEN NEW.aggregate_kind='sobol'
    BEGIN SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM sobol_organization o, sobol_bindings b WHERE o.id=NEW.stream_id
      AND b.work_order_id=NEW.correlation_id AND o.head+1=NEW.stream_version
      AND json_extract(NEW.payload_json,'$.revision')=b.semantic_revision+1)
      THEN RAISE(ABORT,'sobol_ordinal_conflict') END; END`;
  yield* sql`CREATE TRIGGER sobol_facts_advance AFTER INSERT ON orchestration_events WHEN NEW.aggregate_kind='sobol'
    BEGIN UPDATE sobol_organization SET head=NEW.stream_version WHERE id=NEW.stream_id;
      UPDATE sobol_bindings SET semantic_revision=semantic_revision+1 WHERE work_order_id=NEW.correlation_id; END`;

  // Source order and wall clocks are unavailable for old permits. Emit explicitly attributed genesis snapshots.
  yield* sql.unsafe(`WITH source(work_order_id,command_id,rank,identity,event_type,payload) AS (
    SELECT b.work_order_id,b.command_id,1,b.command_id,'sobol.order.bound',${record("binding", "b")} FROM sobol_bindings b
    UNION ALL SELECT b.work_order_id,b.command_id,2,t.invocation_id,'sobol.tool.reserved',${record("tool", "t")}
      FROM sobol_tool_reservations t JOIN sobol_bindings b USING(work_order_id)
    UNION ALL SELECT b.work_order_id,b.command_id,3,a.attempt_id,'sobol.model.imported',${record("attempt", "a")}
      FROM sobol_model_attempts a JOIN sobol_bindings b USING(work_order_id)),
    numbered AS (SELECT *,row_number() OVER (ORDER BY work_order_id,rank,identity) AS ordinal,
      row_number() OVER (PARTITION BY work_order_id ORDER BY rank,identity) AS rev FROM source)
    INSERT INTO orchestration_events ${columns}
    SELECT 'sobol:'||o.id||':'||n.ordinal,'sobol',o.id,n.ordinal,n.event_type,strftime('%Y-%m-%dT%H:%M:%fZ','now'),
      n.command_id,NULL,n.work_order_id,'server',json_object('schemaVersion',1,'revision',n.rev,'record',json(n.payload)),
      json_object('origin','a1-snapshot','principal','upgrade-123'),2 FROM numbered n CROSS JOIN sobol_organization o ORDER BY n.ordinal`);

  const [head] = yield* sql<{
    id: string;
    head: number;
  }>`SELECT id,head FROM sobol_organization WHERE singleton=1`;
  if (!head) return yield* Effect.fail(new Error("missing_sobol_head"));
  const imported =
    yield* sql<SemanticRow>`SELECT stream_id,stream_version,event_type,correlation_id,payload_json,metadata_json FROM orchestration_events WHERE aggregate_kind='sobol' AND stream_id=${head.id} ORDER BY stream_version`;
  yield* Effect.try(() => replay(imported, head.id, head.head));

  const triggers = [
    {
      name: "binding",
      event: "sobol.order.bound",
      table: "sobol_bindings",
      operation: "INSERT",
      kind: "binding",
      principal: "'local-owner-intent'",
    },
    {
      name: "tool",
      event: "sobol.tool.reserved",
      table: "sobol_tool_reservations",
      operation: "INSERT",
      kind: "tool",
      principal: "'worker:'||b.worker_id",
    },
    {
      name: "reserve",
      event: "sobol.model.reserved",
      table: "sobol_model_attempts",
      operation: "INSERT",
      kind: "attempt",
      principal: "'worker:'||b.worker_id",
    },
    {
      name: "settle",
      event: "sobol.model.settled",
      table: "sobol_model_attempts",
      operation: "UPDATE OF state",
      kind: "attempt",
      principal: "'worker:'||b.worker_id",
    },
  ] as const;
  for (const { name, event, table, operation, kind, principal } of triggers) {
    const change = name === "settle" ? "WHEN OLD.state='unknown' AND NEW.state='settled'" : "";
    const bound = `b.work_order_id=NEW.work_order_id AND b.generation=NEW.generation${kind === "attempt" ? " AND b.native_session_id=NEW.session_id" : ""}`;
    yield* sql.unsafe(`CREATE TRIGGER sobol_fact_${name} AFTER ${operation} ON ${table} ${change} BEGIN
      SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM sobol_bindings b WHERE ${bound}) THEN RAISE(ABORT,'unbound_sobol_fact') END;
      INSERT INTO orchestration_events ${columns} SELECT 'sobol:'||o.id||':'||(o.head+1),'sobol',o.id,o.head+1,'${event}',
        strftime('%Y-%m-%dT%H:%M:%fZ','now'),b.command_id,NULL,b.work_order_id,'server',
        json_object('schemaVersion',1,'revision',b.semantic_revision+1,'record',${record(kind, "NEW")}),
        json_object('origin','live','principal',${principal}),2 FROM sobol_bindings b CROSS JOIN sobol_organization o WHERE ${bound}; END`);
  }
});
