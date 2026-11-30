export const workerCaptureSchema=[
  `CREATE TABLE sobol_control_worker_captures(
    thread TEXT NOT NULL, attempt TEXT NOT NULL, invocation TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('report','screenshot')),
    work_order TEXT NOT NULL, generation INTEGER NOT NULL, run TEXT NOT NULL, native_session TEXT NOT NULL,
    source_tree TEXT NOT NULL, preview_url TEXT NOT NULL, report_oid TEXT NOT NULL, binding TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','complete','failed')), worker_id TEXT, image_id TEXT, report_sha256 TEXT,
    png_oid TEXT, png_sha256 TEXT, size_bytes INTEGER,
    PRIMARY KEY(attempt,invocation),
    CHECK(status<>'complete' OR (worker_id IS NOT NULL AND image_id IS NOT NULL AND report_sha256 IS NOT NULL
      AND (kind='report' OR (png_oid IS NOT NULL AND png_sha256 IS NOT NULL AND size_bytes>0))))
  )`,
  "CREATE UNIQUE INDEX sobol_worker_single_operation ON sobol_control_worker_captures(thread) WHERE status='pending'",
  `CREATE TRIGGER sobol_worker_capture_seal BEFORE UPDATE ON sobol_control_worker_captures
     WHEN OLD.status<>'pending' OR NEW.status='pending' OR NEW.attempt<>OLD.attempt OR NEW.invocation<>OLD.invocation
       OR NEW.thread<>OLD.thread OR NEW.kind<>OLD.kind OR NEW.work_order<>OLD.work_order OR NEW.generation<>OLD.generation
       OR NEW.run<>OLD.run OR NEW.native_session<>OLD.native_session OR NEW.source_tree<>OLD.source_tree
       OR NEW.preview_url<>OLD.preview_url OR NEW.report_oid<>OLD.report_oid OR NEW.binding<>OLD.binding
     BEGIN SELECT RAISE(ABORT,'immutable native worker observation'); END`,
  `CREATE TRIGGER sobol_worker_capture_keep BEFORE DELETE ON sobol_control_worker_captures
     BEGIN SELECT RAISE(ABORT,'immutable native worker observation'); END`,
] as const;
