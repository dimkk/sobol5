import { digest, isRecord } from "./intent.ts";

export const lineGrantPrefix = "@sobol/replaceLine/v1/app.mjs/";
const hex = /^[0-9a-f]{64}$/;
export const lineGrant = (source: string, old: string) =>
  lineGrantPrefix + source + "/" + digest(old);
export const lineReservation = (grant: string) =>
  digest(JSON.stringify(["shell", grant]));

function line(value: unknown): string {
  if (
    typeof value !== "string" ||
    !value.trim() ||
    !value.isWellFormed() ||
    /[\0-\x1f\x7f\u2028\u2029]/u.test(value) ||
    Buffer.byteLength(value) > 300
  )
    throw new Error("invalid_scoped_line");
  return value.trim();
}

export function lineEdit(input: unknown, grants: string[]) {
  if (!isRecord(input) || Object.keys(input).length !== 2)
    throw new Error("invalid_scoped_edit");
  const oldLine = line(input.oldLine),
    newLine = line(input.newLine);
  if (oldLine === newLine) throw new Error("unchanged_scoped_line");
  const matches = grants.filter((grant) => {
    if (!grant.startsWith(lineGrantPrefix)) return false;
    const [source, old, ...extra] = grant
      .slice(lineGrantPrefix.length)
      .split("/");
    return (
      !!source &&
      !!old &&
      !extra.length &&
      hex.test(source) &&
      old === digest(oldLine)
    );
  });
  if (matches.length !== 1) throw new Error("ambiguous_or_missing_line_grant");
  const grant = matches[0]!;
  const source = grant.slice(
    lineGrantPrefix.length,
    lineGrantPrefix.length + 64,
  );
  // Keep exactly the model's effective arguments, source CAS and scoped target in the immutable digest.
  const action = digest(
    JSON.stringify(["replaceLine", "app.mjs", source, oldLine, newLine]),
  );
  return { grant, source, oldLine, newLine, action };
}

export type LineEditFact = ReturnType<typeof lineEdit> & {
  invocationId: string;
};
export function decodeLineFact(
  record: unknown,
  grants: string[],
): LineEditFact {
  if (
    !isRecord(record) ||
    typeof record.invocationId !== "string" ||
    !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$/.test(record.invocationId)
  )
    throw new Error("invalid_line_edit_fact");
  const value = lineEdit(
    { oldLine: record.oldLine, newLine: record.newLine },
    grants,
  );
  if (
    Object.keys(record).length !== 6 ||
    Object.entries(value).some(([k, v]) => record[k] !== v)
  )
    throw new Error("line_edit_facts_differ");
  return { ...value, invocationId: record.invocationId };
}
