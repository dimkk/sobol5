// Verify the native Git object's format-dependent SHA directly over its bytes.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { createHash } from "node:crypto";
import { installedVerifierKeys } from "./reviewVerifierKeys.ts";
// The existing native review protocol pins immutable objects with the Git executable.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { execFile } from "node:child_process";
// The existing native verifier reads the installed public key file.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { readFile } from "node:fs/promises";
// Reject relative authority and object-store paths before an asynchronous Git command.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { isAbsolute } from "node:path";
import { promisify } from "node:util";
import * as Schema from "effect/Schema";

export class SignedReviewError extends Schema.TaggedError<SignedReviewError,{readonly brand:unique symbol}>()("SignedReviewError",{cause:Schema.Unknown}){
  override get message(){return this.cause instanceof Error?this.cause.message:"invalid_signed_review";}
}
export const invalidReview=(cause:unknown)=>new SignedReviewError({cause});
import { canonical, command, shaBytes, signed } from "./reviewProof.ts";

const git = promisify(execFile);

export async function readReviewBlob(dir: string, oid: string, limit: number) {
  const options = {
    encoding: "buffer" as const,
    timeout: 10000,
    maxBuffer: limit + 1024,
    env: {
      PATH: process.env.PATH,
      LC_ALL: "C",
      GIT_CONFIG_GLOBAL: "/dev/null",
      GIT_CONFIG_NOSYSTEM: "1",
      GIT_NO_LAZY_FETCH: "1",
      GIT_ALLOW_PROTOCOL: "",
      GIT_NO_REPLACE_OBJECTS: "1",
    },
  };
  const size = Number(
    (await git("git", ["--git-dir", dir, "cat-file", "-s", oid], options)).stdout.toString().trim(),
  );
  if (!Number.isSafeInteger(size) || size < 1 || size > limit)
    throw new Error("invalid_review_object_size");
  const bytes = (await git("git", ["--git-dir", dir, "cat-file", "blob", oid], options)).stdout;
  const actual = createHash(oid.length === 40 ? "sha1" : "sha256")
    .update("blob " + bytes.length + "\0")
    .update(bytes)
    .digest("hex");
  if (size !== bytes.length || actual !== oid) throw new Error("invalid_review_object");
  return bytes;
}

export async function prepareReview(
  value: unknown,
  dir = process.env.SOBOL_ORG_GIT_DIR,
  trust = process.env.SOBOL_VERIFIER_PUBLIC_KEY,
) {
  const cmd = command(value);
  if (!dir || !trust || !isAbsolute(dir) || !isAbsolute(trust))
    throw new Error("missing_verifier_authority");
  const [receiptBytes, artifact, criteria, input, pem] = await Promise.all([
    readReviewBlob(dir, cmd.receiptOid, 65536),
    readReviewBlob(dir, cmd.artifactOid, 12 * 1024 * 1024),
    readReviewBlob(dir, cmd.criteriaOid, 65536),
    readReviewBlob(dir, cmd.inputOid, 262144),
    readFile(trust),
  ]);

  const receipt: unknown = JSON.parse(receiptBytes.toString());
  if (!receiptBytes.equals(Buffer.from(canonical(receipt))))
    throw new Error("noncanonical_verdict");
  let accepted: { spki: string; proof: ReturnType<typeof signed> } | undefined;
  for (const spki of installedVerifierKeys(pem)) {
    try { accepted = { spki, proof: signed(receipt, spki) }; break; }
    catch { /* Another installed independent signer may own this verdict. */ }
  }
  if (!accepted) throw new Error("invalid_verifier_proof");
  const { proof, spki } = accepted;
  if (
    proof.artifact !== shaBytes(artifact) ||
    proof.criteria !== shaBytes(criteria) ||
    proof.input !== shaBytes(input)
  )
    throw new Error("signed_bytes_do_not_match");
  return { command: cmd, workOrderId: proof.workOrderId, receipt, spki };
}

// Pins are immutable, content-addressed and outside producer write access. A crash
// between the Git and SQLite commits can leave only already-validated unreferenced pins.
export async function pinReview(dir: string, cmd: ReturnType<typeof command>, digest: string) {
  const prefix = "refs/sobol/reviews/" + digest + "/";
  const args = ["--git-dir", dir, "-c", "core.hooksPath=/dev/null", "-c", "core.fsync=reference"];
  const options = {
    timeout: 10000,
    maxBuffer: 65536,
    env: {
      PATH: process.env.PATH,
      LC_ALL: "C",
      GIT_CONFIG_GLOBAL: "/dev/null",
      GIT_CONFIG_NOSYSTEM: "1",
      GIT_NO_LAZY_FETCH: "1",
      GIT_ALLOW_PROTOCOL: "",
      GIT_NO_REPLACE_OBJECTS: "1",
    },
  };
  const refs = await git(
    "git",
    [...args, "for-each-ref", "--format=%(refname) %(objectname)", prefix],
    options,
  );
  const present = new Map(
    refs.stdout
      .trim()
      .split("\n")
      .filter(Boolean)
      .map((line) => line.split(" ") as [string, string]),
  );
  const expected = {
    input: cmd.inputOid,
    artifact: cmd.artifactOid,
    criteria: cmd.criteriaOid,
    evidence: cmd.receiptOid,
  };
  const operations = ["start"];
  for (const [role, oid] of Object.entries(expected)) {
    const name = prefix + role;
    if (!present.has(name)) operations.push("create " + name + " " + oid);
    else if (present.get(name) === oid) operations.push("verify " + name + " " + oid);
    else throw new Error("review_pin_conflict");
  }
  operations.push("prepare", "commit", "");
  await new Promise<void>((resolve, reject) => {
    const child = execFile("git", [...args, "update-ref", "--stdin"], options, (error) =>
      error ? reject(error) : resolve(),
    );
    child.stdin!.on("error", reject);
    child.stdin!.end(operations.join("\n"));
  });
}
