import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";

// Outcome facts use the retained Sobol event stream. The only materialized side
// record is the existing native command receipt used to reconcile a lost ACK.
export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  yield* sql`CREATE INDEX sobol_review_by_work ON orchestration_events(correlation_id,sequence DESC)
    WHERE aggregate_kind='sobol' AND event_type='sobol.review.recorded'`;
  for (const op of ["UPDATE", "DELETE"])
    yield* sql.unsafe(`CREATE TRIGGER sobol_review_receipt_no_${op} BEFORE ${op} ON orchestration_command_receipts
      WHEN OLD.command_type='sobol.review.submit' BEGIN SELECT RAISE(ABORT,'immutable_review_receipt'); END`);
  yield* sql`CREATE TRIGGER sobol_review_receipt_no_replace BEFORE INSERT ON orchestration_command_receipts
    WHEN EXISTS (SELECT 1 FROM orchestration_command_receipts WHERE command_id=NEW.command_id AND command_type='sobol.review.submit')
    BEGIN SELECT RAISE(ABORT,'immutable_review_receipt'); END`;
});
