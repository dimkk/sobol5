const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const kinds = new Set(["primary", "compaction", "generate", "title"]);
export const validAttemptId = (v: unknown): v is string => typeof v === "string" && uuid.test(v);
export const validDigest = (v: unknown): v is string =>
  typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
export const validRequestKind = (v: unknown): v is string => typeof v === "string" && kinds.has(v);
export const validUsage = (v: unknown): v is number =>
  typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
export const validFixtureUrl = (url: unknown, approved: string): url is string =>
  typeof url === "string" &&
  url === approved &&
  /^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/v1\/chat\/completions$/.test(url);

// Historical migration consumers import the v1 profile from this module.
export { fixtureModel, localModel, localRepairModel, pricingProfile, supportedFixtureModel } from "./legacyEngineeringSelection.ts";
