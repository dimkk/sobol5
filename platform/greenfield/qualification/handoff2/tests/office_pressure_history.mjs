import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { measureHistorical } from "../office_pressure.mjs";
import { officeProgram } from "../../../../../product/apps/server/src/sobol/officeProgram.ts";
import { runOrg } from "../../../../../product/apps/server/src/sobol/orgTime.ts";
import { orgSchema } from "../../../../../product/apps/server/src/sobol/orgSchema.ts";
import { officeSchema } from "../../../../../product/apps/server/src/sobol/officeSchema.ts";
import { officeBranchSchema } from "../../../../../product/apps/server/src/sobol/officeBranchSchema.ts";
import { nativeHistorySchema } from "../../../../../product/apps/server/src/sobol/officeNativeHistory.ts";

test("the pressure observer compares five distinct fixed-cut pairs on the native query path", async () => {
  const db = new DatabaseSync(":memory:");
  try {
    db.exec("PRAGMA foreign_keys=ON");
    for (const ddl of [...orgSchema, ...officeSchema, ...officeBranchSchema, ...nativeHistorySchema]) db.exec(ddl);
    db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
      INSERT INTO auth_sessions VALUES('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL)`);
    const call = (operation, input) => {
      db.exec("BEGIN IMMEDIATE");
      try {
        const response = runOrg(db, null, officeProgram({channel:"office", sessionId:"owner"}, operation, input));
        db.exec("COMMIT");
        return response;
      } catch (error) {
        db.exec("ROLLBACK");
        throw error;
      }
    };
    const org = call("organization.create", {requestId:randomUUID(), expected:{policyRevision:1},
      args:{name:"Compare distinct cuts", initialState:"paused", advisorDefinitionRef:{id:"advisor",digest:"sha256:"+"a".repeat(64)}}});
    assert.equal(org.status,"succeeded");
    const scope = org.resultRef.scope, expected = {policyRevision:1, branchRevision:org.branchRevision, activationGeneration:0};
    let head = org.commitSeq;
    for (let i=0; i<40; i++) {
      const row = call("scope.pause", {scope, requestId:randomUUID(), expected, args:{reason:"historical compare fixture"}});
      assert.equal(row.status,"succeeded");
      expected.branchRevision = row.branchRevision;
      head = row.commitSeq;
    }
    const query = (op, scope, args, readPoint, page) => call(op, {scope, args, readPoint, page});
    const result = await measureHistorical(query, scope, org.commitSeq, head, 40, 40);
    assert.deepEqual(result.distinctPairs.map(p => [p.left.commitSeq,p.right.commitSeq]),
      [[4,16],[4,32],[4,38],[38,4],[16,38]].map(pair => pair.map(value => org.commitSeq+value)));
    assert.deepEqual(result.beforeReads, result.afterReads);
    assert.equal(result.beforeReads.commitSeq, head);
    assert.equal(result.eventsReadMs.samples,20);
    assert.equal(result.compareMs.samples,5);
    assert.equal(result.distinctCompareMs.samples,5);
    assert.equal(new Set(result.distinctPairs.map(p => p.responseSha256)).size,5);
  } finally { db.close(); }
});
