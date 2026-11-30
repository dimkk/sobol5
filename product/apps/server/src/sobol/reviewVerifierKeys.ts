// SPKI parsing and Ed25519 verification use the source review protocol's native key type.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import {createPublicKey} from "node:crypto";

/** The existing installation trust file may contain independent Ed25519 public keys. */
export function installedVerifierKeys(pem:Buffer):string[] {
  if(!pem.length||pem.length>8192)throw Error("invalid_verifier_key_set");
  const text=pem.toString("ascii").trim();
  const pattern=/-----BEGIN PUBLIC KEY-----[\sA-Za-z0-9+/=]+?-----END PUBLIC KEY-----/g;
  const blocks=text.match(pattern);
  if(!blocks?.length||blocks.length>16||text.replace(pattern,"").trim())throw Error("invalid_verifier_key_set");
  const keys=blocks.map(block=>{
    const key=createPublicKey(block);
    if(key.asymmetricKeyType!=="ed25519")throw Error("unsupported_verifier_key");
    return key.export({format:"der",type:"spki"}).toString("base64");
  });
  if(new Set(keys).size!==keys.length)throw Error("duplicate_verifier_key");
  return keys;
}
