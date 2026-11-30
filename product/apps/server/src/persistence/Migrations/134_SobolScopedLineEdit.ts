import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  yield* sql`CREATE TABLE sobol_scoped_line_edits (
    work_order_id TEXT NOT NULL, generation INTEGER NOT NULL, invocation_id TEXT NOT NULL,
    source_digest TEXT NOT NULL, body TEXT NOT NULL CHECK(json_valid(body)),
    PRIMARY KEY(work_order_id,generation,invocation_id), UNIQUE(work_order_id,generation,source_digest),
    FOREIGN KEY(work_order_id,generation,invocation_id)
      REFERENCES sobol_tool_reservations(work_order_id,generation,invocation_id)
  ) STRICT`;
  yield* sql`CREATE TRIGGER sobol_line_fact AFTER INSERT ON sobol_scoped_line_edits BEGIN
    INSERT INTO orchestration_events
    (event_id,aggregate_kind,stream_id,stream_version,event_type,occurred_at,command_id,correlation_id,
      actor_kind,payload_json,metadata_json,application_event_version)
    SELECT 'sobol:'||o.id||':'||(o.head+1),'sobol',o.id,o.head+1,'sobol.line-edit.reserved',
      strftime('%Y-%m-%dT%H:%M:%fZ','now'),b.command_id,b.work_order_id,'server',
      json_object('schemaVersion',1,'revision',b.semantic_revision+1,'record',json(NEW.body)),
      json_object('origin','live','principal','worker:'||b.worker_id),2
      FROM sobol_bindings b CROSS JOIN sobol_organization o WHERE b.work_order_id=NEW.work_order_id AND b.generation=NEW.generation;
  END`;
  yield* sql`CREATE TRIGGER sobol_line_fact_no_replace BEFORE INSERT ON sobol_scoped_line_edits
    WHEN EXISTS (SELECT 1 FROM sobol_scoped_line_edits e WHERE e.work_order_id=NEW.work_order_id AND e.generation=NEW.generation
      AND (e.invocation_id=NEW.invocation_id OR e.source_digest=NEW.source_digest))
    BEGIN SELECT RAISE(ABORT,'immutable_scoped_line_edit'); END`;
  yield* sql`CREATE TRIGGER sobol_line_fact_no_update BEFORE UPDATE ON sobol_scoped_line_edits
    BEGIN SELECT RAISE(ABORT,'immutable_scoped_line_edit'); END`;
  yield* sql`CREATE TRIGGER sobol_line_fact_no_delete BEFORE DELETE ON sobol_scoped_line_edits
    BEGIN SELECT RAISE(ABORT,'immutable_scoped_line_edit'); END`;
});
