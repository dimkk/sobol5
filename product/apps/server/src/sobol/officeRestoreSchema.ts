export const officeRestoreSchema = [
  `CREATE TABLE sobol_control_exports (
    manifest_digest TEXT PRIMARY KEY, branch TEXT NOT NULL REFERENCES sobol_control_branches(branch),
    checkpoint_id TEXT NOT NULL REFERENCES sobol_control_points(id),
    publication_id TEXT NOT NULL UNIQUE REFERENCES sobol_control_commits(operation_id) DEFERRABLE INITIALLY DEFERRED
  ) STRICT`,
  `CREATE TABLE sobol_control_restores (
    branch TEXT PRIMARY KEY REFERENCES sobol_control_branches(branch),
    source_authority TEXT NOT NULL, source_org TEXT NOT NULL, source_branch TEXT NOT NULL, source_namespace TEXT NOT NULL,
    source_seq INTEGER NOT NULL CHECK(source_seq>=0), source_rev INTEGER NOT NULL CHECK(source_rev>=0),
    checkpoint_id TEXT NOT NULL, checkpoint_digest TEXT NOT NULL, native_digest TEXT NOT NULL REFERENCES sobol_org_imports(digest),
    manifest_digest TEXT NOT NULL
  ) STRICT`,
  ...["sobol_control_exports","sobol_control_restores"].flatMap(table=>["DELETE","UPDATE"].map(action=>
    `CREATE TRIGGER ${table}_no_${action} BEFORE ${action} ON ${table}
     BEGIN SELECT RAISE(ABORT,'immutable transfer provenance'); END`)),
] as const;
