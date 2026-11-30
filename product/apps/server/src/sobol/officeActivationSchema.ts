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
    instance TEXT NOT NULL, model TEXT NOT NULL, title TEXT NOT NULL, prompt TEXT NOT NULL,
    create_id TEXT NOT NULL UNIQUE, dispatch_id TEXT NOT NULL UNIQUE, message TEXT NOT NULL UNIQUE,
    prepared INTEGER NOT NULL DEFAULT 0, submitted INTEGER NOT NULL DEFAULT 0,
    run TEXT, attempt TEXT, provider_thread TEXT, provider_session TEXT, native_session TEXT,
    stop_id TEXT UNIQUE, credential_id TEXT UNIQUE, settled INTEGER NOT NULL DEFAULT 0, UNIQUE(activation,order_id), UNIQUE(instance,native_session)
  ) STRICT`,
  "CREATE INDEX sobol_native_order_lookup ON sobol_control_native_orders(order_id,activation)",
  `CREATE TABLE sobol_control_activation_receipts(operation TEXT NOT NULL REFERENCES sobol_control_activations(id),
    seq INTEGER NOT NULL PRIMARY KEY, receipt TEXT NOT NULL) STRICT`,
  ...["sobol_control_activations","sobol_control_native_orders","sobol_control_activation_receipts"].map(name =>
    `CREATE TRIGGER ${name}_keep BEFORE DELETE ON ${name} BEGIN SELECT RAISE(ABORT,'retained activation'); END`),
] as const;
