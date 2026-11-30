import assert from "node:assert/strict";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { canonical } from "./orgTime.ts";
import { shaBytes } from "./reviewProof.ts";
import { verifyFile } from "./verifyHistory.ts";

/** Each negative case is a different restored database, including the original signed stream. */
export function checkPartialReviewRestores(
  source: string,
  dir: string,
  trust: ReadonlySet<string>,
) {
  const original = new DatabaseSync(source);
  try {
    assert.equal(
      original
        .prepare(
          "SELECT count(*) AS n FROM sobol_org_approvals WHERE json_extract(body,'$.mode')='owner'",
        )
        .get()?.n,
      1,
    );
    assert.equal(
      original
        .prepare(
          "SELECT count(*) AS n FROM sobol_org_approvals WHERE json_extract(body,'$.mode')='verified'",
        )
        .get()?.n,
      1,
    );
    let count = 0;
    function incomplete(change: (db: DatabaseSync) => void, reason: RegExp) {
      const file = join(dir, "incomplete-review-" + ++count + ".sqlite");
      original.prepare("VACUUM INTO ?").run(file);
      const damaged = new DatabaseSync(file);
      try {
        change(damaged);
      } finally {
        damaged.close();
      }
      assert.throws(() => verifyFile(file, trust), reason);
    }
    incomplete((db) => {
      db.exec("DROP TRIGGER sobol_org_approvals_immutable_delete");
      db.exec("DELETE FROM sobol_org_approvals WHERE json_extract(body,'$.mode')='verified'");
    }, /review_graph_closure_mismatch/);
    incomplete((db) => {
      db.exec("DROP TRIGGER sobol_org_approvals_immutable_update");
      db.exec(
        "UPDATE sobol_org_approvals SET body=json_set(body,'$.criteriaVersion','wrong') WHERE json_extract(body,'$.mode')='verified'",
      );
    }, /review_graph_closure_mismatch/);
    incomplete((db) => {
      db.exec("DROP TRIGGER sobol_org_receipts_immutable_delete");
      db.exec("DELETE FROM sobol_org_receipts WHERE request='decide'");
    }, /review_graph_closure_mismatch/);
    incomplete((db) => {
      db.exec("DROP TRIGGER sobol_org_events_immutable_delete");
      db.exec("DELETE FROM sobol_org_events WHERE branch='base' AND subject='approved'");
    }, /review_graph_closure_mismatch|event gap/);
    incomplete((db) => {
      db.prepare(
        "INSERT INTO sobol_org_approvals SELECT ?,body FROM sobol_org_approvals WHERE json_extract(body,'$.mode')='verified'",
      ).run("d".repeat(64));
    }, /orphan_verified_review_seal/);
    incomplete((db) => {
      const found = db
        .prepare(
          "SELECT body FROM sobol_org_versions WHERE json_extract(body,'$.state')='verified-accepted'",
        )
        .get();
      const body = canonical({ ...JSON.parse(String(found?.body)), key: "unrecorded" });
      db.prepare("INSERT INTO sobol_org_versions VALUES(?,?)").run(shaBytes(body), body);
    }, /orphan_verified_review_version/);
    assert.ok(verifyFile(source, trust).ordinal > 0);
  } finally {
    original.close();
  }
}
