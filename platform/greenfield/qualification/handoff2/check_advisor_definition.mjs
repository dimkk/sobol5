import {createHash, createPublicKey, verify} from "node:crypto";
import {readFileSync} from "node:fs";

// This public fixture identity only authenticates the prescribed test definition.
const signerSha256 = "abdc55db4d9f535db1689dfef74dcbc6cb5bda027fcb43fb74804d8e2bd2c967";
function canonical(value) {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  return "{" + Object.keys(value).sort().map(key => JSON.stringify(key) + ":" + canonical(value[key])).join(",") + "}";
}
const envelope = JSON.parse(readFileSync(0, "utf8"));
const spki = Buffer.from(envelope.spki, "base64");
const signature = Buffer.from(envelope.signature, "base64");
const key = createPublicKey({format:"der", type:"spki", key:spki});
if (Object.keys(envelope).sort().join(",") !== "body,signature,spki" ||
    spki.toString("base64") !== envelope.spki || signature.toString("base64") !== envelope.signature ||
    key.asymmetricKeyType !== "ed25519" || signature.length !== 64 ||
    createHash("sha256").update(spki).digest("hex") !== signerSha256 ||
    !verify(null, Buffer.from(canonical(envelope.body)), key, signature)) {
  throw new Error("The retained advisor definition failed independent signature verification");
}
process.stdout.write(signerSha256);
