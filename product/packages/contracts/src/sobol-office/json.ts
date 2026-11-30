export const SOBOL_BYTE_LIMIT = 65536;
const encoder = new TextEncoder();
const hasUnpairedSurrogate = (value: string) => /[\uD800-\uDFFF]/u.test(value);

// The synchronous wire parser runs in browsers and the standalone native verifier before Effect starts.
// @effect-diagnostics-next-line extendsNativeError:off
export class SobolContractError extends Error {
  readonly _tag = "SobolContractError";
  readonly code: "SCHEMA_INVALID" | "INVALID_ARGUMENT" | "PAYLOAD_TOO_LARGE" | "READ_POINT_MISMATCH" | "SCOPE_MISMATCH" | "MANIFEST_INVALID";
  constructor(code: SobolContractError["code"], message: string) {
    super(message);
    this.code = code;
    this.name = "SobolContractError";
  }
}

export function invalid(message: string): never {
  throw new SobolContractError("INVALID_ARGUMENT", message);
}

export function bounded(text: string, limit = SOBOL_BYTE_LIMIT): Uint8Array {
  if (text.length > limit) throw new SobolContractError("PAYLOAD_TOO_LARGE", "Payload exceeds its UTF-8 byte limit");
  const bytes = encoder.encode(text);
  if (bytes.length > limit) throw new SobolContractError("PAYLOAD_TOO_LARGE", "Payload exceeds its UTF-8 byte limit");
  return bytes;
}

// Emit sorted members directly. JSON.stringify reorders integer-like object keys.
export function canonical(value: unknown, native = false): string {
  const visiting = new Set<object>();
  function render(item: unknown): string {
    if (item === null || typeof item === "boolean") return JSON.stringify(item);
    if (typeof item === "string") {
      if (hasUnpairedSurrogate(item)) invalid("Unpaired surrogate");
      return JSON.stringify(item);
    }
    if (typeof item === "number") {
      if (native ? !Number.isFinite(item) : !Number.isSafeInteger(item)) invalid("Invalid JSON number");
      return JSON.stringify(item);
    }
    if (typeof item !== "object" || visiting.has(item)) invalid("Expected a finite JSON value");
    visiting.add(item);
    let result: string;
    if (Array.isArray(item)) {
      result = "[" + Array.from(item, render).join(",") + "]";
    } else {
      const proto = Object.getPrototypeOf(item);
      if (proto !== Object.prototype && proto !== null) invalid("Expected a JSON object");
      const entries = Object.entries(item).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
      result = "{" + entries.map(([key, v]) => {
        if (hasUnpairedSurrogate(key) || (!native && /[^\x00-\x7F]/u.test(key))) invalid("Invalid JSON member name");
        return JSON.stringify(key) + ":" + render(v);
      }).join(",") + "}";
    }
    visiting.delete(item);
    return result;
  }
  try {
    return render(value);
  } catch (error) {
    if (error instanceof RangeError) invalid("JSON nesting exceeds runtime depth");
    throw error;
  }
}

// Object-only decoders already lost duplicate keys and numeric lexemes. Use
// this entry point while the native transport still owns raw JSON bodies.
export function parseSobolJson(text: string, native = false): unknown {
  bounded(text);
  let value: unknown;
  try { value = JSON.parse(text); } catch { invalid("Malformed JSON"); }
  const objects: Array<Set<string> | null> = [];
  const tokens = /"(?:\\.|[^"\\])*"|[{}\[\]:]|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/gu;
  let lastKey = "";
  for (const match of text.matchAll(tokens)) {
    const token = match[0];
    if (token === "{") objects.push(new Set());
    else if (token === "[") objects.push(null);
    else if (token === "}" || token === "]") objects.pop();
    else if (token.startsWith('"')) lastKey = token;
    else if (token === ":") {
      const object = objects.at(-1);
      const key: string = JSON.parse(lastKey);
      if (object?.has(key)) invalid("Duplicate JSON object member");
      object?.add(key);
    } else if (!native && /[.eE]/u.test(token)) invalid("Domain numbers must be safe integers");
  }
  canonical(value, native);
  return value;
}
