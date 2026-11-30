import type { SobolOwnerCommand } from "@t3tools/contracts";
import * as Schema from "effect/Schema";

export function localOrganizationOrigin(url: URL): URL {
  if (
    url.protocol !== "http:" ||
    !["127.0.0.1", "localhost", "[::1]"].includes(url.hostname) ||
    url.username ||
    url.password ||
    url.search ||
    url.hash ||
    url.pathname !== "/"
  )
    throw new Error("Local T3 unavailable");
  const target = new URL("/api/sobol/v1/organization", url.origin);
  if (target.hostname === "localhost") target.hostname = "127.0.0.1";
  return target;
}

const result = Schema.decodeUnknownSync(
  Schema.Record(Schema.String, Schema.Json),
);
export async function postOwnerOperation(
  target: URL,
  bearer: string,
  command: SobolOwnerCommand,
) {
  const response = await fetch(target, {
    method: "POST",
    redirect: "error",
    cache: "no-store",
    credentials: "omit",
    headers: {
      "content-type": "application/json",
      authorization: "Bearer " + bearer,
    },
    body: JSON.stringify(command),
    signal: AbortSignal.timeout(30_000),
  });
  if (!response.ok)
    throw new Error(
      response.status === 403
        ? "Owner access required"
        : "Organization command rejected",
    );
  return result(await response.json());
}
