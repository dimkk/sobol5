// Immutable descriptors retain a public cut independently of the native content
// digest. Two requests at different commitSeq values can name identical bytes.
export const officeBranchSchema = [
  `CREATE TABLE sobol_control_points (
    id TEXT PRIMARY KEY,
    branch TEXT NOT NULL REFERENCES sobol_control_branches(branch),
    root TEXT, extent TEXT NOT NULL CHECK(extent IN ('self','subtree')),
    source_seq INTEGER NOT NULL CHECK(source_seq>=0), source_rev INTEGER NOT NULL CHECK(source_rev>=0),
    native_digest TEXT NOT NULL REFERENCES sobol_org_points(digest),
    digest TEXT NOT NULL, label TEXT NOT NULL, descriptor TEXT NOT NULL,
    publication_id TEXT NOT NULL UNIQUE REFERENCES sobol_control_commits(operation_id) DEFERRABLE INITIALLY DEFERRED
  ) STRICT`,
  "CREATE INDEX sobol_control_points_branch ON sobol_control_points(branch,source_seq)",
  `CREATE TABLE sobol_control_lineage (
    branch TEXT PRIMARY KEY REFERENCES sobol_control_branches(branch),
    parent_branch TEXT NOT NULL REFERENCES sobol_control_branches(branch),
    checkpoint_id TEXT NOT NULL REFERENCES sobol_control_points(id),
    continuation TEXT NOT NULL CHECK(continuation IN ('native','portable')),
    publication_id TEXT NOT NULL UNIQUE REFERENCES sobol_control_commits(operation_id) DEFERRABLE INITIALLY DEFERRED
  ) STRICT`,
  ...["sobol_control_points", "sobol_control_lineage"].flatMap(table =>
    ["UPDATE", "DELETE"].map(action =>
      `CREATE TRIGGER ${table}_no_${action} BEFORE ${action} ON ${table}
       BEGIN SELECT RAISE(ABORT,'immutable Office history'); END`,
    ),
  ),
] as const;
