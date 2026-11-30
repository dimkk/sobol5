export const officeAcceptanceSchema=[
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
