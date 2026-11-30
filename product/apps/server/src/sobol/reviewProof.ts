import { createHash, createPublicKey, verify } from "node:crypto";
import { isRecord } from "./intent.ts";

export const shaBytes = (data: string | Buffer) => createHash("sha256").update(data).digest("hex");
const sha = /^[a-f0-9]{64}$/;
const oid = /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/;
function reject(): never {
  throw new Error("invalid_verifier_proof");
}
export function canonical(value: unknown, depth = 0): string {
  if (depth > 12) return reject();
  if (
    value === null ||
    typeof value === "boolean" ||
    (typeof value === "number" && Number.isSafeInteger(value))
  )
    return JSON.stringify(value);
  if (typeof value === "string" && value.isWellFormed()) return JSON.stringify(value);
  if (Array.isArray(value) && value.length <= 128)
    return "[" + value.map((v) => canonical(v, depth + 1)).join(",") + "]";
  if (!isRecord(value)) return reject();
  const keys = Object.keys(value).sort();
  if (keys.length > 128 || keys.some((k) => !/^[a-zA-Z0-9_.-]{1,128}$/.test(k))) return reject();
  return (
    "{" + keys.map((k) => JSON.stringify(k) + ":" + canonical(value[k], depth + 1)).join(",") + "}"
  );
}
const short = (v: unknown): v is string =>
  typeof v === "string" && /^[A-Za-z0-9][A-Za-z0-9._:-]{0,39}$/.test(v);
const rev = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
const objectId = (v: unknown): v is string => typeof v === "string" && oid.test(v);
export function command(value: unknown) {
  if (!isRecord(value) || value.op !== "review.submit") return reject();
  const {
    branch,
    request,
    expected,
    order,
    result,
    criteria,
    key,
    generation,
    expectedPlanRevision,
    artifactOid,
    criteriaOid,
    inputOid,
    receiptOid,
  } = value;
  if (
    Object.keys(value).length !== 14 ||
    !short(branch) ||
    !short(request) ||
    !short(order) ||
    !short(key) ||
    !short(result) ||
    !short(criteria) ||
    !rev(generation) ||
    generation < 1 ||
    !rev(expectedPlanRevision) ||
    expectedPlanRevision < 1 ||
    !rev(expected) ||
    ![artifactOid, criteriaOid, inputOid, receiptOid].every(objectId)
  )
    return reject();
  return {
    op: "review.submit" as const,
    branch,
    request,
    expected,
    order,
    result,
    criteria,
    key,
    generation,
    expectedPlanRevision,
    artifactOid: artifactOid as string,
    criteriaOid: criteriaOid as string,
    inputOid: inputOid as string,
    receiptOid: receiptOid as string,
  };
}
export const reviewCommandId = (request: string) => "sobol.review:" + shaBytes(request);

export function signed(raw: unknown, spki: string) {
  if (
    !isRecord(raw) ||
    Object.keys(raw).length !== 2 ||
    !isRecord(raw.body) ||
    typeof raw.signature !== "string"
  )
    return reject();
  const { body, signature } = raw;
  const { binding, decision, evidence, format } = body;
  if (
    Object.keys(body).length !== 4 ||
    (format !== "sobol.verdict.v1" && format !== "sobol.tally-verdict.v1") ||
    (decision !== "accepted" && decision !== "repair" && decision !== "blocked") ||
    !isRecord(binding) ||
    Object.keys(binding).length !== 6 ||
    typeof binding.workOrderId !== "string" ||
    !rev(binding.generation) ||
    binding.generation < 1 ||
    ![binding.input, binding.criteria, binding.plan, binding.artifact].every(
      (v) => typeof v === "string" && sha.test(v),
    ) ||
    !(isRecord(evidence) || Array.isArray(evidence)) ||
    Object.keys(evidence).length === 0
  )
    return reject();
  const encoded = canonical(body);
  const bytes = Buffer.from(spki, "base64");
  const sig = Buffer.from(signature, "base64");
  if (
    Buffer.byteLength(encoded) > 32768 ||
    sig.length !== 64 ||
    sig.toString("base64") !== signature ||
    bytes.length !== 44 ||
    bytes.toString("base64") !== spki ||
    !bytes.subarray(0, 12).equals(Buffer.from("302a300506032b6570032100", "hex"))
  )
    return reject();
  const key = createPublicKey({ key: bytes, type: "spki", format: "der" });
  if (key.asymmetricKeyType !== "ed25519" || !verify(null, Buffer.from(encoded), key, sig))
    return reject();
  return {
    workOrderId: binding.workOrderId,
    generation: binding.generation,
    input: binding.input as string,
    criteria: binding.criteria as string,
    plan: binding.plan as string,
    artifact: binding.artifact as string,
    decision,
    evidence,
    principal: "verifier:" + shaBytes(bytes),
    proof: shaBytes(canonical(raw)),
  };
}

export type ReviewFact = {
  command: ReturnType<typeof command>;
  workOrderId: string;
  receipt: unknown;
  spki: string;
};
export function fact(value: unknown) {
  if (
    !isRecord(value) ||
    Object.keys(value).length !== 4 ||
    typeof value.spki !== "string" ||
    typeof value.workOrderId !== "string"
  )
    return reject();
  const cmd = command(value.command);
  const proof = signed(value.receipt, value.spki);
  if (
    !proof.workOrderId.startsWith("s5.") ||
    value.workOrderId !== proof.workOrderId ||
    proof.generation !== cmd.generation
  )
    return reject();
  return { cmd, proof };
}

export function summary(record: ReviewFact) {
  const { cmd, proof } = fact(record);
  return {
    decision: proof.decision,
    artifactRef: "sha256:" + proof.artifact,
    criteriaRef: "sha256:" + proof.criteria,
    planRef: "sha256:" + proof.plan,
    planRevision: cmd.expectedPlanRevision,
    receiptRef: "sha256:" + proof.proof,
    // This bounded excerpt is untrusted data. The complete signed observation is retained.
    observed: canonical(proof.evidence).slice(0, 640),
  };
}
