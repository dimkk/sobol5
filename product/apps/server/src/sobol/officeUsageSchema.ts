export const officeUsageSchema=[
  `CREATE TABLE sobol_control_charge_evidence (
    branch TEXT NOT NULL REFERENCES sobol_control_branches(branch),rev INTEGER NOT NULL,
    attempt TEXT NOT NULL REFERENCES sobol_control_charges(attempt),action TEXT NOT NULL CHECK(action IN ('reserve','settle')),
    account TEXT NOT NULL,work TEXT NOT NULL,path TEXT NOT NULL CHECK(json_valid(path)),amount TEXT NOT NULL CHECK(json_valid(amount)),
    PRIMARY KEY(attempt,action),UNIQUE(branch,rev)) STRICT`,
  "CREATE INDEX sobol_control_usage_scope_cut ON sobol_control_charge_evidence(branch,rev,work)",
  ...["UPDATE","DELETE"].map(action=>`CREATE TRIGGER sobol_control_usage_no_${action} BEFORE ${action} ON sobol_control_charge_evidence
    BEGIN SELECT RAISE(ABORT,'immutable scoped usage evidence'); END`),
] as const;
