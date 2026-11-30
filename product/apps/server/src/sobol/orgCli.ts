// Finite offline fixture entry. Live mutations go through T3's authenticated owner route.
import { DatabaseSync } from "node:sqlite";
import {
  closeSync,
  existsSync,
  fsyncSync,
  linkSync,
  lstatSync,
  mkdtempSync,
  openSync,
  readFileSync,
  rmSync,
} from "node:fs";
import { dirname, join } from "node:path";
import { orgSchema } from "./orgSchema.ts";
import { orgTransaction } from "./orgTime.ts";

const fixtureId = 0x53423546;
function sync(path: string) {
  const fd = openSync(path, "r");
  try {
    fsyncSync(fd);
  } finally {
    closeSync(fd);
  }
}
function initialize(path: string, command: unknown) {
  const parent = dirname(path),
    temporary = mkdtempSync(join(parent, ".sobol-init-")),
    staged = join(temporary, "fixture.sqlite");
  try {
    closeSync(openSync(staged, "wx", 0o600));
    const db = new DatabaseSync(staged);
    let result;
    try {
      db.exec(
        "PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL; PRAGMA journal_mode=WAL; BEGIN IMMEDIATE",
      );
      for (const stmt of orgSchema) db.exec(stmt);
      db.exec("PRAGMA application_id=" + fixtureId + "; COMMIT");
      result = orgTransaction(db, command);
      db.exec("PRAGMA wal_checkpoint(TRUNCATE)");
    } finally {
      db.close();
    }
    sync(staged);
    try {
      linkSync(staged, path);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "EEXIST") return undefined;
      throw error;
    }
    sync(parent);
    return result;
  } finally {
    rmSync(temporary, { recursive: true, force: true });
  }
}
function main() {
  const path = process.argv[2];
  if (!path || process.argv.length !== 3)
    throw new Error("usage: node orgCli.ts DATABASE < command.json");
  const command = JSON.parse(readFileSync(0, "utf8")) as { op?: string };
  const read = ["view", "replay", "compare", "export"].includes(
    command?.op ?? "",
  );
  if (!existsSync(path)) {
    if (command.op !== "init" && command.op !== "restore")
      throw new Error("new fixture requires init or restore");
    const result = initialize(path, command);
    if (result !== undefined) return result;
  }
  if (!lstatSync(path).isFile())
    throw new Error("use a regular database in a trusted control directory");
  const db = new DatabaseSync(path, { readOnly: read });
  try {
    db.exec("PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000");
    if (
      !read &&
      (db.prepare("PRAGMA application_id").get()?.application_id !==
        fixtureId ||
        db
          .prepare(
            "SELECT 1 FROM sqlite_schema WHERE name='orchestration_events'",
          )
          .get())
    )
      throw new Error(
        "mutating live T3 state requires native T3 owner authorization",
      );
    return orgTransaction(db, command);
  } finally {
    db.close();
  }
}
try {
  console.log(JSON.stringify(main()));
} catch (error) {
  console.error(
    error instanceof Error ? error.message : "organization command failed",
  );
  process.exitCode = 1;
}
