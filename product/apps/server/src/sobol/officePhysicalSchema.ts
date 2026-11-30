// The existing T3 wallet transaction creates one immutable attribution for each
// accepted physical dispatch. Historical turn charges have no synthetic rows.
export const officePhysicalSchema = [
  `CREATE TABLE sobol_control_native_grants(
    thread TEXT PRIMARY KEY REFERENCES sobol_control_native_orders(thread),
    turn_attempt TEXT NOT NULL UNIQUE, bearer_sha TEXT NOT NULL UNIQUE CHECK(length(bearer_sha)=64),
    wall_ceiling INTEGER CHECK(wall_ceiling>0)
  ) STRICT`,
  `CREATE TABLE sobol_control_native_physical(
    attempt TEXT PRIMARY KEY REFERENCES sobol_control_charges(attempt),
    turn_attempt TEXT NOT NULL REFERENCES sobol_control_native_grants(turn_attempt),
    work_order_id TEXT NOT NULL, generation INTEGER NOT NULL CHECK(generation>0), logical_id TEXT NOT NULL,
    session_id TEXT NOT NULL, model TEXT NOT NULL, endpoint TEXT NOT NULL, kind TEXT NOT NULL,
    body_digest TEXT NOT NULL CHECK(length(body_digest)=64),
    max_input INTEGER NOT NULL CHECK(max_input>=0), max_output INTEGER NOT NULL CHECK(max_output>0),
    max_wall INTEGER NOT NULL CHECK(max_wall>0)
  ) STRICT`,
  ...["UPDATE", "DELETE"].map(action =>
    `CREATE TRIGGER sobol_issued_grant_no_${action} BEFORE ${action} ON sobol_control_native_grants
       BEGIN SELECT RAISE(ABORT,'immutable native grant'); END`),
  "CREATE INDEX sobol_native_physical_order ON sobol_control_native_physical(work_order_id)",
  "CREATE INDEX sobol_native_physical_turn ON sobol_control_native_physical(turn_attempt)",
  ...["UPDATE", "DELETE"].map(action =>
    `CREATE TRIGGER sobol_physical_no_${action} BEFORE ${action} ON sobol_control_native_physical
       BEGIN SELECT RAISE(ABORT,'immutable physical attempt'); END`),
  "CREATE VIEW sobol_delegated_physical_spend AS SELECT work_order_id AS work FROM sobol_model_attempts UNION ALL SELECT work_order_id AS work FROM sobol_control_native_physical",
  ...[["sobol_control_native_physical", "work_order_id"], ["sobol_model_attempts", "work_order_id"]].map(([table, key]) =>
    `CREATE TRIGGER sobol_physical_units_${table} BEFORE INSERT ON ${table}
     WHEN EXISTS(SELECT 1 FROM sobol_delegation_grants g WHERE g.work_order=NEW.${key} AND
       (g.state<>'active' OR g.expires_at<=unixepoch() OR
        (SELECT COUNT(*) FROM sobol_delegated_physical_spend WHERE work=g.work_order) +
        COALESCE((SELECT SUM(units-returned) FROM sobol_delegation_grants WHERE parent_order=g.work_order),0)>=g.units))
     BEGIN SELECT RAISE(ABORT,'delegation physical budget exhausted, expired or closed'); END`),
] as const;
