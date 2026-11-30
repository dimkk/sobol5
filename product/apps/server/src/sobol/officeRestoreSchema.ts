export const officeRestoreSchema = [
  `CREATE TABLE sobol_control_restores (
    branch TEXT PRIMARY KEY REFERENCES sobol_control_branches(branch),
    source_authority TEXT NOT NULL, source_org TEXT NOT NULL, source_branch TEXT NOT NULL, source_namespace TEXT NOT NULL,
    source_seq INTEGER NOT NULL CHECK(source_seq>=0), source_rev INTEGER NOT NULL CHECK(source_rev>=0),
    checkpoint_id TEXT NOT NULL, checkpoint_digest TEXT NOT NULL, native_digest TEXT NOT NULL REFERENCES sobol_org_imports(digest),
    manifest_digest TEXT NOT NULL
  ) STRICT`,
  ...["DELETE","UPDATE"].map(action=>
    `CREATE TRIGGER sobol_control_restores_no_${action} BEFORE ${action} ON sobol_control_restores
     BEGIN SELECT RAISE(ABORT,'immutable restore provenance'); END`),
] as const;
