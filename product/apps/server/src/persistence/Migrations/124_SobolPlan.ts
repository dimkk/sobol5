import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  yield* sql`CREATE TABLE sobol_plan_profiles(work_order_id TEXT PRIMARY KEY REFERENCES sobol_bindings(work_order_id),generation INTEGER NOT NULL,current_revision INTEGER NOT NULL CHECK(current_revision>=0),UNIQUE(work_order_id,generation)) STRICT`;
  yield* sql`CREATE TABLE sobol_plan_contexts(work_order_id TEXT NOT NULL,generation INTEGER NOT NULL,context_key TEXT NOT NULL,expected_revision INTEGER NOT NULL CHECK(expected_revision>=0),PRIMARY KEY(work_order_id,generation,context_key),FOREIGN KEY(work_order_id,generation) REFERENCES sobol_plan_profiles(work_order_id,generation)) STRICT`;
  yield* sql`CREATE TABLE sobol_plan_blobs(digest TEXT PRIMARY KEY,body TEXT NOT NULL) STRICT`;
  yield* sql`CREATE TABLE sobol_plan_versions(work_order_id TEXT NOT NULL,generation INTEGER NOT NULL,revision INTEGER NOT NULL,expected_revision INTEGER NOT NULL CHECK(revision=expected_revision+1),context_key TEXT NOT NULL,invocation_id TEXT NOT NULL,digest TEXT NOT NULL REFERENCES sobol_plan_blobs(digest),native_command_id TEXT UNIQUE NOT NULL,command_digest TEXT NOT NULL,PRIMARY KEY(work_order_id,generation,revision),UNIQUE(work_order_id,generation,invocation_id),FOREIGN KEY(work_order_id,generation,context_key) REFERENCES sobol_plan_contexts(work_order_id,generation,context_key)) STRICT`;
  for (const table of ["sobol_plan_blobs", "sobol_plan_versions", "sobol_plan_contexts"]) {
    for (const op of ["UPDATE", "DELETE"])
      yield* sql.unsafe(
        `CREATE TRIGGER ${table}_no_${op} BEFORE ${op} ON ${table} BEGIN SELECT RAISE(ABORT,'immutable_plan_data'); END`,
      );
  }
  // SQLite can implement REPLACE without firing DELETE triggers. Refuse duplicate keys before conflict resolution.
  for (const [table, condition] of Object.entries({
    sobol_plan_blobs: "digest=NEW.digest",
    sobol_plan_contexts:
      "work_order_id=NEW.work_order_id AND generation=NEW.generation AND context_key=NEW.context_key",
    sobol_plan_versions:
      "native_command_id=NEW.native_command_id OR (work_order_id=NEW.work_order_id AND generation=NEW.generation AND (revision=NEW.revision OR invocation_id=NEW.invocation_id))",
    sobol_plan_profiles: "work_order_id=NEW.work_order_id",
  }))
    yield* sql.unsafe(
      `CREATE TRIGGER ${table}_no_replace BEFORE INSERT ON ${table} WHEN EXISTS (SELECT 1 FROM ${table} WHERE ${condition}) BEGIN SELECT RAISE(ABORT,'immutable_plan_data'); END`,
    );
  yield* sql`CREATE TRIGGER sobol_plan_profile_no_delete BEFORE DELETE ON sobol_plan_profiles BEGIN SELECT RAISE(ABORT,'immutable_plan_profile'); END`;
  yield* sql`CREATE TRIGGER sobol_plan_profile_check_update BEFORE UPDATE ON sobol_plan_profiles WHEN NEW.work_order_id<>OLD.work_order_id OR NEW.generation<>OLD.generation OR NEW.current_revision<>OLD.current_revision+1 BEGIN SELECT RAISE(ABORT,'invalid_plan_revision'); END`;
  for (const op of ["UPDATE", "DELETE"])
    yield* sql.unsafe(
      `CREATE TRIGGER sobol_plan_receipt_no_${op} BEFORE ${op} ON orchestration_command_receipts WHEN OLD.command_type='sobol.plan.record' BEGIN SELECT RAISE(ABORT,'immutable_plan_receipt'); END`,
    );
  yield* sql`CREATE TRIGGER sobol_plan_receipt_no_replace BEFORE INSERT ON orchestration_command_receipts WHEN EXISTS (SELECT 1 FROM orchestration_command_receipts WHERE command_id=NEW.command_id AND command_type='sobol.plan.record') BEGIN SELECT RAISE(ABORT,'immutable_plan_receipt'); END`;
  const facts = [
    {
      name: "enabled",
      table: "sobol_plan_profiles",
      command: "b.command_id",
      principal: "'local-owner-intent'",
      fields: "'workOrderId',b.work_order_id,'generation',b.generation",
    },
    {
      name: "committed",
      table: "sobol_plan_versions",
      command: "NEW.native_command_id",
      principal: "'worker:'||b.worker_id",
      fields:
        "'workOrderId',b.work_order_id,'generation',b.generation,'contextKey',NEW.context_key,'invocationId',NEW.invocation_id,'expectedRevision',NEW.expected_revision,'planRevision',NEW.revision,'digest',NEW.digest,'commandId',NEW.native_command_id,'commandDigest',NEW.command_digest",
    },
  ] as const;
  for (const f of facts)
    yield* sql.unsafe(`CREATE TRIGGER sobol_plan_fact_${f.name} AFTER INSERT ON ${f.table} BEGIN
    SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM sobol_bindings b WHERE b.work_order_id=NEW.work_order_id AND b.generation=NEW.generation) THEN RAISE(ABORT,'unbound_plan') END;
    INSERT INTO orchestration_events(event_id,aggregate_kind,stream_id,stream_version,event_type,occurred_at,command_id,correlation_id,actor_kind,payload_json,metadata_json,application_event_version)
    SELECT 'sobol:'||o.id||':'||(o.head+1),'sobol',o.id,o.head+1,'sobol.plan.${f.name}',strftime('%Y-%m-%dT%H:%M:%fZ','now'),${f.command},b.work_order_id,'server',
      json_object('schemaVersion',1,'revision',b.semantic_revision+1,'record',json_object(${f.fields})),json_object('origin','live','principal',${f.principal}),2
    FROM sobol_bindings b CROSS JOIN sobol_organization o WHERE b.work_order_id=NEW.work_order_id; END`);
});
