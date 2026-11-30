export const officeActivationSchema = [
  `CREATE TABLE sobol_control_activations(
    id TEXT PRIMARY KEY, branch TEXT NOT NULL, org TEXT NOT NULL, root TEXT, extent TEXT NOT NULL,
    request TEXT NOT NULL, caller TEXT NOT NULL, principal TEXT NOT NULL, policy INTEGER NOT NULL,
    generation INTEGER NOT NULL, revision INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('preparing','ready','running','failed','cancelled')), reason TEXT
  ) STRICT`,
  `CREATE TABLE sobol_control_native_orders(
    thread TEXT PRIMARY KEY, activation TEXT NOT NULL REFERENCES sobol_control_activations(id),
    order_id TEXT NOT NULL, order_key TEXT NOT NULL, project TEXT NOT NULL, model_id TEXT NOT NULL,
    review_context TEXT,previous_thread TEXT,repair_marker TEXT,repair_evidence TEXT,workspace_key TEXT NOT NULL, tree_oid TEXT, sealed_tree TEXT, instance TEXT NOT NULL, model TEXT NOT NULL, title TEXT NOT NULL, prompt TEXT NOT NULL,
    create_id TEXT NOT NULL UNIQUE, dispatch_id TEXT NOT NULL UNIQUE, message TEXT NOT NULL UNIQUE,
    prepared INTEGER NOT NULL DEFAULT 0, submitted INTEGER NOT NULL DEFAULT 0,
    run TEXT, attempt TEXT, provider_thread TEXT, provider_session TEXT, native_session TEXT,
    stop_id TEXT UNIQUE, credential_id TEXT UNIQUE, credential_digest TEXT, mcp_policy INTEGER, usage_problem TEXT, settled INTEGER NOT NULL DEFAULT 0, UNIQUE(activation,order_id), UNIQUE(order_id,repair_marker), UNIQUE(instance,native_session)
  ) STRICT`,
  "CREATE TABLE sobol_control_native_results(thread TEXT NOT NULL REFERENCES sobol_control_native_orders(thread), artifact_key TEXT NOT NULL,path TEXT NOT NULL,oid TEXT NOT NULL,PRIMARY KEY(thread,path)) STRICT",
  "CREATE TABLE sobol_control_declared_effects(order_id TEXT NOT NULL,token TEXT NOT NULL,action_digest TEXT NOT NULL,origin_commit INTEGER NOT NULL REFERENCES sobol_control_commits(seq),PRIMARY KEY(order_id,token),UNIQUE(order_id,action_digest)) STRICT",
  "CREATE TRIGGER sobol_declared_effect_no_update BEFORE UPDATE ON sobol_control_declared_effects BEGIN SELECT RAISE(ABORT,'immutable declared effect'); END",
  "CREATE TRIGGER sobol_declared_effect_no_delete BEFORE DELETE ON sobol_control_declared_effects BEGIN SELECT RAISE(ABORT,'immutable declared effect'); END",
  "CREATE TABLE sobol_control_input_imports(request TEXT PRIMARY KEY, digest TEXT NOT NULL, response TEXT NOT NULL) STRICT",
  "CREATE INDEX sobol_native_order_lookup ON sobol_control_native_orders(order_id,activation)",
  `CREATE TABLE sobol_control_activation_receipts(operation TEXT NOT NULL REFERENCES sobol_control_activations(id),
    seq INTEGER NOT NULL PRIMARY KEY, receipt TEXT NOT NULL) STRICT`,
  `CREATE TABLE sobol_control_native_observations(seq INTEGER PRIMARY KEY REFERENCES sobol_control_commits(seq),
    thread TEXT NOT NULL REFERENCES sobol_control_native_orders(thread), branch TEXT NOT NULL, subject TEXT NOT NULL,
    digest TEXT NOT NULL, body TEXT NOT NULL) STRICT`,
  "CREATE INDEX sobol_native_observation_cut ON sobol_control_native_observations(branch,subject,seq)",
  "CREATE TRIGGER sobol_native_observation_immutable BEFORE UPDATE ON sobol_control_native_observations BEGIN SELECT RAISE(ABORT,'retained observation'); END",
  ...["sobol_control_native_observations","sobol_control_activations","sobol_control_native_orders","sobol_control_activation_receipts"].map(name =>
    `CREATE TRIGGER ${name}_keep BEFORE DELETE ON ${name} BEGIN SELECT RAISE(ABORT,'retained activation'); END`),
] as const;
