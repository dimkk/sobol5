export const officeBudgetSchema=[
  "CREATE TABLE sobol_control_managed(branch TEXT PRIMARY KEY REFERENCES sobol_control_branches(branch)) STRICT",
  "INSERT INTO sobol_control_managed SELECT DISTINCT branch FROM sobol_control_commits WHERE operation IN (\'organization.create\',\'branch.fork\',\'state.restore\') AND json_extract(receipt,\'$.status\')=\'succeeded\'",
  `CREATE TRIGGER sobol_control_manage_native AFTER UPDATE OF receipt ON sobol_control_commits
    WHEN NEW.operation IN (\'organization.create\',\'branch.fork\',\'state.restore\') AND json_extract(NEW.receipt,\'$.status\')=\'succeeded\'
    BEGIN INSERT OR IGNORE INTO sobol_control_managed(branch) VALUES(NEW.branch); END`,
  `CREATE TABLE sobol_control_opening (
    authorization TEXT PRIMARY KEY, digest TEXT NOT NULL, principal TEXT NOT NULL,
    branch TEXT NOT NULL REFERENCES sobol_control_branches(branch), request TEXT NOT NULL UNIQUE, receipt TEXT NOT NULL) STRICT`,
  `CREATE TABLE sobol_control_charges (
    attempt TEXT PRIMARY KEY, branch TEXT NOT NULL REFERENCES sobol_control_branches(branch),
    account TEXT NOT NULL, hold TEXT NOT NULL, started INTEGER NOT NULL, settlement TEXT) STRICT`,
] as const;
