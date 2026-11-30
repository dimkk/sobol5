import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import { test } from "node:test";
import * as Schema from "effect/Schema";
import { SobolOwnerCommand } from "../../../../../packages/contracts/src/sobolOwner.ts";
import {
  localOrganizationOrigin,
  postOwnerOperation,
} from "./sobolOwnerTransport.ts";

test("only typed local operations cross the main process; redirects cannot carry credentials", async () => {
  const valid = Schema.decodeUnknownSync(SobolOwnerCommand);
  assert.throws(() => valid({ op: "put", branch: "other", entity: {} }));
  assert.throws(() =>
    valid({
      op: "checkpoint",
      branch: "main",
      scope: "subtree",
      expected: -1,
      request: "x",
    }),
  );
  for (const url of [
    "https://127.0.0.1",
    "http://remote.invalid",
    "http://localhost/override",
    "http://user@localhost",
    "http://127.0.0.1/?target=x",
  ])
    assert.throws(() => localOrganizationOrigin(new URL(url)));
  assert.equal(
    localOrganizationOrigin(new URL("http://localhost:8811")).href,
    "http://127.0.0.1:8811/api/sobol/v1/organization",
  );
  let redirected = false;
  const server = createServer((req, res) => {
    if (req.url === "/other") {
      redirected = true;
      res.end();
      return;
    }
    assert.equal(req.url, "/api/sobol/v1/organization");
    assert.equal(req.method, "POST");
    assert.equal(req.headers.origin, undefined);
    assert.equal(req.headers.authorization, "Bearer only-in-main");
    res.writeHead(302, { location: "/other" });
    res.end();
  }).listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    const address = server.address();
    assert.ok(address && typeof address === "object");
    await assert.rejects(
      postOwnerOperation(
        localOrganizationOrigin(new URL("http://127.0.0.1:" + address.port)),
        "only-in-main",
        valid({ op: "catalog" }),
      ),
    );
    assert.equal(redirected, false);
  } finally {
    server.closeAllConnections();
    server.close();
  }
});
