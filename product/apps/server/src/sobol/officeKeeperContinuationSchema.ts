export const officeKeeperContinuationSchema = [
  `CREATE TABLE sobol_control_keeper_continuations(
    operation TEXT PRIMARY KEY REFERENCES sobol_control_activations(id),
    attempt TEXT NOT NULL UNIQUE REFERENCES sobol_control_native_physical(attempt)
  ) STRICT`,
  `CREATE TRIGGER sobol_keeper_continuation_no_replace BEFORE INSERT ON sobol_control_keeper_continuations
    WHEN EXISTS(SELECT 1 FROM sobol_control_keeper_continuations WHERE operation=NEW.operation OR attempt=NEW.attempt)
    BEGIN SELECT RAISE(ABORT,'keeper operation result was already dispatched'); END`,
  ...["UPDATE", "DELETE"].map(action =>
    `CREATE TRIGGER sobol_keeper_continuation_no_${action} BEFORE ${action} ON sobol_control_keeper_continuations
     BEGIN SELECT RAISE(ABORT,'immutable keeper operation result'); END`),
] as const;
