import { digest, isRecord } from "./intent.ts";
export function canonicalPlan(raw: unknown) {
  if (
    !isRecord(raw) ||
    Object.keys(raw).length !== 1 ||
    !Array.isArray(raw.steps) ||
    raw.steps.length < 1 ||
    raw.steps.length > 12
  )
    throw new Error("invalid_plan");
  const steps = raw.steps.map((s: unknown) => {
    if (!isRecord(s) || Object.keys(s).length !== 2) throw new Error("invalid_step");
    for (const v of [s.text, s.verify])
      if (
        typeof v !== "string" ||
        v.length > 350 ||
        !v.trim() ||
        /[\x00-\x08\x0b\x0c\x0e-\x1f]/.test(v)
      )
        throw new Error("invalid_step_text");
    return { text: s.text as string, verify: s.verify as string };
  });
  return JSON.stringify({ steps });
}
export const planIdentifier = (v: unknown): v is string =>
  typeof v === "string" && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}$/.test(v);
export const opaqueAttempt = (v: unknown): v is string =>
  typeof v === "string" && v.length > 0 && v.length <= 512 && !/[\x00-\x20\x7f]/.test(v);
export const planCommandDigest = (
  order: string,
  generation: number,
  ctx: string,
  inv: string,
  expected: number,
  blob: string,
) => digest(JSON.stringify(["sobol.plan.record", order, generation, ctx, inv, expected, blob]));
export const planCommandId = (order: string, generation: number, inv: string) =>
  "sobol.plan:" + digest(JSON.stringify([order, generation, inv]));
