import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { dispatchHold } from "./officeBudget.ts";

describe("managed physical request ceiling", () => {
  const ceiling = { inputTokens: 256, outputTokens: 64, wallTimeMs: 10_000 };
  const balance = { money: { currency: "XTS", minorUnits: 100_000 }, tokens: 100_000, wallTimeMs: null };
  it("holds only the physical ceiling at the account's tariff", () => {
    assert.deepEqual(dispatchHold(balance, 1, 4, ceiling), {
      money: { currency: "XTS", minorUnits: 512 }, tokens: 320, wallTimeMs: null,
    });
    assert.deepEqual(dispatchHold({ money: null, tokens: null, wallTimeMs: 20_000 }, 0, 0, ceiling),
      { money: null, tokens: null, wallTimeMs: 10_000 });
  });
  it("rejects oversubscription, unsafe arithmetic and unbounded dispatch", () => {
    assert.throws(() => dispatchHold({ ...balance, tokens: 319 }, 1, 4, ceiling));
    assert.throws(() => dispatchHold(balance, Number.MAX_SAFE_INTEGER, 4, ceiling));
    assert.throws(() => dispatchHold(balance, 1, 4, { ...ceiling, wallTimeMs: 0 }));
    assert.throws(() => dispatchHold(balance, 1, 4, { ...ceiling, inputTokens: -1 }));
  });
});
