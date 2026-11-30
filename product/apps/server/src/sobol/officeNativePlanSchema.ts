// A provider request keeps the exact plan snapshot it saw. All rows share the
// native T3 writer and are immutable across a producer restart or repair.
export const officeNativePlanSchema = [
  `CREATE TABLE sobol_control_plan_snapshots (
    thread TEXT NOT NULL REFERENCES sobol_control_native_orders(thread),
    context TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=0),
    digest TEXT, body TEXT, PRIMARY KEY(thread,context),
    CHECK((revision=0 AND digest IS NULL AND body IS NULL) OR
          (revision>0 AND length(digest)=64 AND body IS NOT NULL))
  ) STRICT`,
  `CREATE TABLE sobol_control_plan_versions (
    thread TEXT NOT NULL, context TEXT NOT NULL, call_id TEXT NOT NULL,
    order_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
    digest TEXT NOT NULL CHECK(length(digest)=64), body TEXT NOT NULL, graph_key TEXT NOT NULL,
    PRIMARY KEY(thread,call_id), UNIQUE(order_id,revision),
    UNIQUE(thread,context),
    FOREIGN KEY(thread,context) REFERENCES sobol_control_plan_snapshots(thread,context)
  ) STRICT`,
  `CREATE TABLE sobol_control_native_plan_posts (
    attempt TEXT PRIMARY KEY REFERENCES sobol_control_native_physical(attempt),
    thread TEXT NOT NULL, context TEXT NOT NULL,
    FOREIGN KEY(thread,context) REFERENCES sobol_control_plan_snapshots(thread,context)
  ) STRICT`,
  ...[
    ["sobol_control_plan_snapshots","thread=NEW.thread AND context=NEW.context"],
    ["sobol_control_plan_versions","(thread=NEW.thread AND (call_id=NEW.call_id OR context=NEW.context)) OR (order_id=NEW.order_id AND revision=NEW.revision)"],
    ["sobol_control_native_plan_posts","attempt=NEW.attempt"],
  ].flatMap(([table,conflict]) => [
    `CREATE TRIGGER ${table}_no_replace BEFORE INSERT ON ${table}
      WHEN EXISTS(SELECT 1 FROM ${table} WHERE ${conflict})
      BEGIN SELECT RAISE(ABORT,'immutable managed plan evidence'); END`,
    ...["UPDATE","DELETE"].map(action =>
      `CREATE TRIGGER ${table}_no_${action} BEFORE ${action} ON ${table}
       BEGIN SELECT RAISE(ABORT,'immutable managed plan evidence'); END`),
  ]),
] as const;
