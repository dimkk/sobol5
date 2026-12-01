import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { dispatchHold, validAmount } from "./officeBudget.ts";

describe("managed physical request ceiling", () => {
  const ceiling = { inputTokens: 256, outputTokens: 64, wallTimeMs: 10_000 };
  const balance = { money: { currency: "XTS", minorUnits: 100_000 }, tokens: 100_000, wallTimeMs: null };
  it("requires a scalar ISO currency and safe integer minor units", () => {
    assert.equal(validAmount(balance), true);
    for (const money of [
      { currency: ["XTS"], minorUnits: 1 }, { currency: "xts", minorUnits: 1 },
      { currency: "XTS", minorUnits: 0.5 }, { currency: "XTS", minorUnits: Number.MAX_SAFE_INTEGER + 1 },
    ]) assert.equal(validAmount({ ...balance, money }), false);
  });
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
