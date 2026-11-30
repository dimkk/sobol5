import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { orgSchema } from "./orgSchema.ts";
import { historicalOrgGraph, orgTransaction, retainHistoricalOfficePoint, runOrg } from "./orgTime.ts";

test("a retained past cut contains only the exact earlier membership and never samples the live runtime", () => {
  const db = new DatabaseSync(":memory:");
  try {
    for (const ddl of orgSchema) db.exec(ddl);
    orgTransaction(db, {op:"init", branch:"source"});
    orgTransaction(db, {op:"put", branch:"source", expected:0, request:"first",
      entity:{key:"org", parent:null, kind:"organization"}});
    orgTransaction(db, {op:"put", branch:"source", expected:1, request:"later",
      entity:{key:"later", parent:"org", kind:"matryoshka"}});
    const cut = runOrg(db, null, historicalOrgGraph("source", 1));
    const point = runOrg(db, null, retainHistoricalOfficePoint(cut, null, "subtree"));
    const replay = runOrg(db, null, retainHistoricalOfficePoint(cut, null, "subtree"));
    assert.deepEqual(replay, point);
    assert.equal(point.nativeCoverage, "unavailable");
    const snapshot = orgTransaction(db, {op:"export", checkpoint:point.checkpoint});
    assert.deepEqual((snapshot.entities as {key:string}[]).map(entity => entity.key), ["org"]);
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_org_points").get()?.n, 1);
    assert.equal(runOrg(db, null, historicalOrgGraph("source")).at, 2);
  } finally {
    db.close();
  }
});
