export const officeHostSchema = [
  `CREATE TABLE sobol_host_targets(
    request TEXT PRIMARY KEY, reservation TEXT NOT NULL UNIQUE, authority TEXT NOT NULL, principal TEXT NOT NULL
  ) STRICT`,
  `CREATE TABLE sobol_host_retirements(
    branch TEXT PRIMARY KEY REFERENCES sobol_control_branches(branch),
    target_authority TEXT NOT NULL, reservation TEXT NOT NULL, manifest_digest TEXT NOT NULL,
    seal TEXT NOT NULL, seal_digest TEXT NOT NULL UNIQUE, principal TEXT NOT NULL,
    UNIQUE(target_authority,reservation)
  ) STRICT`,
  `CREATE TABLE sobol_host_activations(
    branch TEXT PRIMARY KEY REFERENCES sobol_control_branches(branch),
    reservation TEXT NOT NULL UNIQUE REFERENCES sobol_host_targets(reservation),
    source_authority TEXT NOT NULL, source_branch TEXT NOT NULL, seal_digest TEXT NOT NULL UNIQUE,
    generation INTEGER NOT NULL, principal TEXT NOT NULL,
    UNIQUE(source_authority,source_branch)
  ) STRICT`,
  ...["sobol_host_targets","sobol_host_retirements","sobol_host_activations"].flatMap(table =>
    ["UPDATE","DELETE"].map(action =>
      `CREATE TRIGGER ${table}_no_${action} BEFORE ${action} ON ${table} BEGIN SELECT RAISE(ABORT,'immutable host authority'); END`)),
  // Both the offline native CLI and an ordinary scope.resume write this stream.
  `CREATE TRIGGER sobol_host_native_resume BEFORE INSERT ON sobol_org_events
    WHEN NEW.kind='resume' AND (
      EXISTS(SELECT 1 FROM sobol_host_retirements WHERE branch=NEW.branch)
      OR (EXISTS(SELECT 1 FROM sobol_control_restores WHERE branch=NEW.branch)
        AND NOT EXISTS(SELECT 1 FROM sobol_host_activations WHERE branch=NEW.branch)))
    BEGIN SELECT RAISE(ABORT,'production host authority fenced'); END`,
  `CREATE TRIGGER sobol_host_retired_grant BEFORE INSERT ON sobol_control_grants
    WHEN EXISTS(SELECT 1 FROM sobol_host_retirements WHERE branch=NEW.branch)
    OR (EXISTS(SELECT 1 FROM sobol_control_restores WHERE branch=NEW.branch)
      AND NOT EXISTS(SELECT 1 FROM sobol_host_activations WHERE branch=NEW.branch))
    BEGIN SELECT RAISE(ABORT,'production host authority fenced'); END`,
] as const;
