export const officeDelegationSchema=[
  `CREATE TABLE sobol_control_delegation_profiles (
    parent TEXT PRIMARY KEY, attempts INTEGER NOT NULL CHECK(attempts BETWEEN 1 AND 1000),
    classes TEXT NOT NULL CHECK(json_valid(classes)), request TEXT NOT NULL UNIQUE, digest TEXT NOT NULL) STRICT`,
  `CREATE TABLE sobol_control_delegate_bounds (
    work TEXT PRIMARY KEY REFERENCES sobol_delegation_grants(work_order),parent TEXT NOT NULL,
    target TEXT NOT NULL CHECK(json_valid(target)),classes TEXT NOT NULL CHECK(json_valid(classes)),
    budget TEXT NOT NULL) STRICT`,
] as const;
