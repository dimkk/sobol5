// Only transport-neutral authority, publication positions and receipts live here.
// The existing Sobol graph, its event history and its native admission fences
// remain in the same T3 database and keep their existing identities.
export const officeSchema = [
  "CREATE TABLE sobol_control_authority (singleton INTEGER PRIMARY KEY CHECK(singleton=1), id TEXT NOT NULL, policy INTEGER NOT NULL CHECK(policy>=1)) STRICT",
  "INSERT INTO sobol_control_authority VALUES(1,lower(hex(randomblob(16))),1)",
  `CREATE TABLE sobol_control_branches (
     branch TEXT PRIMARY KEY REFERENCES sobol_org_branches(branch), org TEXT NOT NULL,
     name TEXT NOT NULL, creator TEXT NOT NULL, advisor TEXT,
     generation INTEGER NOT NULL DEFAULT 0 CHECK(generation>=0)) STRICT`,
  `CREATE TABLE sobol_control_grants (
     principal TEXT NOT NULL, branch TEXT NOT NULL REFERENCES sobol_control_branches(branch),
     root TEXT NOT NULL, permission TEXT NOT NULL, epoch INTEGER NOT NULL,
     PRIMARY KEY(principal,branch,root,permission)) STRICT`,
  `CREATE TABLE sobol_control_commits (
     seq INTEGER PRIMARY KEY AUTOINCREMENT, branch TEXT NOT NULL REFERENCES sobol_control_branches(branch),
     rev INTEGER NOT NULL, generation INTEGER NOT NULL, policy INTEGER NOT NULL,
     recorded TEXT NOT NULL, principal TEXT NOT NULL, request TEXT NOT NULL,
     operation_id TEXT NOT NULL UNIQUE, digest TEXT NOT NULL, operation TEXT NOT NULL,
     subject TEXT, event_type TEXT NOT NULL, receipt TEXT, UNIQUE(principal,request)) STRICT`,
  "CREATE INDEX sobol_control_branch_seq ON sobol_control_commits(branch,seq)",
  `CREATE TRIGGER sobol_control_receipt_once BEFORE UPDATE ON sobol_control_commits
    WHEN OLD.receipt IS NOT NULL OR NEW.receipt IS NULL
    BEGIN SELECT RAISE(ABORT,'immutable control receipt'); END`,
  `CREATE TRIGGER sobol_control_commit_keep BEFORE DELETE ON sobol_control_commits
    BEGIN SELECT RAISE(ABORT,'immutable control commit'); END`,
  ...["INSERT","UPDATE","DELETE"].map(action =>
    "CREATE TRIGGER sobol_control_policy_"+action+" AFTER "+action+
    " ON sobol_control_grants BEGIN UPDATE sobol_control_authority SET policy=policy+1 WHERE singleton=1; END"),
] as const;
