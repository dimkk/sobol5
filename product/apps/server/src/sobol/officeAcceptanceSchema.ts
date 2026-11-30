export const managedReviewSchema=[
  "CREATE INDEX IF NOT EXISTS sobol_office_managed_review ON orchestration_events(correlation_id,sequence DESC) WHERE aggregate_kind='sobol-office-review' AND event_type='sobol.review.recorded'",
  "CREATE TRIGGER IF NOT EXISTS sobol_managed_review_no_UPDATE BEFORE UPDATE ON orchestration_events WHEN OLD.aggregate_kind='sobol-office-review' OR NEW.aggregate_kind='sobol-office-review' BEGIN SELECT RAISE(ABORT,'immutable managed review'); END",
  "CREATE TRIGGER IF NOT EXISTS sobol_managed_review_no_DELETE BEFORE DELETE ON orchestration_events WHEN OLD.aggregate_kind='sobol-office-review' BEGIN SELECT RAISE(ABORT,'immutable managed review'); END",
  "CREATE TRIGGER IF NOT EXISTS sobol_managed_review_no_replace BEFORE INSERT ON orchestration_events WHEN EXISTS(SELECT 1 FROM orchestration_events WHERE aggregate_kind='sobol-office-review' AND (event_id=NEW.event_id OR sequence=NEW.sequence OR (NEW.aggregate_kind='sobol-office-review' AND stream_id=NEW.stream_id AND stream_version=NEW.stream_version))) BEGIN SELECT RAISE(ABORT,'immutable managed review'); END",
] as const;
export const officeAcceptanceSchema=[
  ...managedReviewSchema,
  `CREATE TABLE sobol_office_review_requests (
    review_origin TEXT PRIMARY KEY, producer_origin TEXT NOT NULL, artifact_origin TEXT NOT NULL, criteria_origin TEXT NOT NULL,
    artifact_digest TEXT NOT NULL, criteria_digest TEXT NOT NULL, criteria_revision INTEGER NOT NULL
  ) STRICT`,
  `CREATE TABLE sobol_office_review_records (
    marker_origin TEXT PRIMARY KEY, marker_digest TEXT NOT NULL, review_origin TEXT NOT NULL UNIQUE REFERENCES sobol_office_review_requests(review_origin),
    event_id TEXT NOT NULL UNIQUE, native_decision_origin TEXT NOT NULL, reviewer_identity TEXT NOT NULL
  ) STRICT`,
  ...([["sobol_office_review_requests","review_origin"],["sobol_office_review_records","marker_origin"]] as const).map(([table,key])=>
    "CREATE TRIGGER "+table+"_no_replace BEFORE INSERT ON "+table+" WHEN EXISTS(SELECT 1 FROM "+table+" WHERE "+key+"=NEW."+key+") BEGIN SELECT RAISE(ABORT,'immutable Office review'); END"),
  "CREATE TRIGGER sobol_office_review_records_unique BEFORE INSERT ON sobol_office_review_records WHEN EXISTS (SELECT 1 FROM sobol_office_review_records WHERE review_origin=NEW.review_origin OR event_id=NEW.event_id) BEGIN SELECT RAISE(ABORT,'duplicate independent review'); END",
  ...["sobol_office_review_requests","sobol_office_review_records"].flatMap(table=>["UPDATE","DELETE"].map(op=>
    "CREATE TRIGGER "+table+"_no_"+op+" BEFORE "+op+" ON "+table+" BEGIN SELECT RAISE(ABORT,'immutable Office review'); END"))
];
