export const officePhysicalPriceSchema = [
  `CREATE TABLE sobol_control_native_prices(
    attempt TEXT PRIMARY KEY REFERENCES sobol_control_native_physical(attempt) DEFERRABLE INITIALLY DEFERRED,
    model_id TEXT NOT NULL, input_rate INTEGER NOT NULL CHECK(input_rate>=0),
    output_rate INTEGER NOT NULL CHECK(output_rate>=0)
  ) STRICT`,
  `CREATE TRIGGER sobol_physical_price_no_replace BEFORE INSERT ON sobol_control_native_prices
     WHEN EXISTS(SELECT 1 FROM sobol_control_native_prices WHERE attempt=NEW.attempt)
     BEGIN SELECT RAISE(ABORT,'immutable physical dispatch price'); END`,
  ...["UPDATE","DELETE"].map(action =>
    `CREATE TRIGGER sobol_physical_price_no_${action} BEFORE ${action} ON sobol_control_native_prices
      BEGIN SELECT RAISE(ABORT,'immutable physical dispatch price'); END`),
] as const;
