// Organization versions and lineage are retained beside T3's execution ledger in statev2.sqlite.
export const orgSchema = [
  "CREATE TABLE sobol_org_versions(digest TEXT PRIMARY KEY, body TEXT NOT NULL) STRICT",
  "CREATE TABLE sobol_org_imports(digest TEXT PRIMARY KEY, body TEXT NOT NULL) STRICT",
  `CREATE TABLE sobol_org_branches(branch TEXT PRIMARY KEY, namespace TEXT NOT NULL UNIQUE DEFAULT (lower(hex(randomblob(16)))), base TEXT REFERENCES sobol_org_points(digest),
    imported TEXT REFERENCES sobol_org_imports(digest), CHECK(base IS NULL OR imported IS NULL)) STRICT`,
  `CREATE TABLE sobol_org_events(branch TEXT NOT NULL REFERENCES sobol_org_branches(branch),
    rev INTEGER NOT NULL CHECK(rev>0), kind TEXT NOT NULL CHECK(kind IN ('put','pause','resume')),
    subject TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(branch,rev)) STRICT`,
  `CREATE TABLE sobol_org_points(digest TEXT PRIMARY KEY, branch TEXT NOT NULL REFERENCES sobol_org_branches(branch),
    at INTEGER NOT NULL, root TEXT, scope TEXT NOT NULL, coverage TEXT NOT NULL, observations TEXT NOT NULL) STRICT`,
  "CREATE TABLE sobol_org_approvals(digest TEXT PRIMARY KEY, body TEXT NOT NULL) STRICT",
  "CREATE TABLE sobol_org_receipts(request TEXT PRIMARY KEY, digest TEXT NOT NULL, reply TEXT NOT NULL) STRICT",
  ...(
    [
      "versions",
      "imports",
      "branches",
      "events",
      "points",
      "approvals",
      "receipts",
    ] as const
  ).flatMap((name) => {
    const table = "sobol_org_" + name;
    const same =
      name === "events"
        ? "branch=NEW.branch AND rev=NEW.rev"
        : name === "branches"
          ? "branch=NEW.branch OR namespace=NEW.namespace"
          : name === "receipts"
            ? "request=NEW.request"
            : "digest=NEW.digest";
    return [
      `CREATE TRIGGER ${table}_immutable_update BEFORE UPDATE ON ${table} BEGIN SELECT RAISE(ABORT,'immutable organization fact'); END`,
      `CREATE TRIGGER ${table}_immutable_delete BEFORE DELETE ON ${table} BEGIN SELECT RAISE(ABORT,'immutable organization fact'); END`,
      `CREATE TRIGGER ${table}_no_replace BEFORE INSERT ON ${table} WHEN EXISTS(SELECT 1 FROM ${table} WHERE ${same})
       BEGIN SELECT RAISE(ABORT,'existing organization fact'); END`,
    ];
  }),
];
