import { execFile } from "node:child_process";
import { isAbsolute } from "node:path";
import { promisify } from "node:util";
import { isRecord } from "./intent.ts";

const git = promisify(execFile);
export function offlineGitEnv() {
  return {
    PATH: process.env.PATH,
    GIT_CONFIG_GLOBAL: "/dev/null",
    GIT_CONFIG_NOSYSTEM: "1",
    GIT_ALLOW_PROTOCOL: "",
    GIT_NO_LAZY_FETCH: "1",
    GIT_NO_REPLACE_OBJECTS: "1",
    LC_ALL: "C",
  };
}

export async function putVisibleTranscript(text: string) {
  const dir = process.env.SOBOL_ORG_GIT_DIR;
  if (!dir || !isAbsolute(dir))
    throw new Error("visible transcript requires owner Git store");
  const oid = await new Promise<string>((resolve, reject) => {
    const proc = execFile(
      "git",
      ["--git-dir", dir, "hash-object", "-w", "--stdin"],
      { env: offlineGitEnv(), timeout: 30000 },
      (err, out) => (err ? reject(err) : resolve(out.trim())),
    );
    proc.stdin?.on("error", reject);
    proc.stdin?.end(text, "utf8");
  });
  if (!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(oid))
    throw new Error("invalid transcript Git object");
  await pinBatch(dir, [oid]);
  return oid;
}

async function pinBatch(dir: string, ids: string[]) {
  const opts = {
    env: offlineGitEnv(),
    timeout: 30_000,
    maxBuffer: 1024 * 1024,
  };
  const prefix = "refs/sobol/assets/";
  for (let attempt = 0; attempt < 2; attempt++) {
    const names = ids.map((id) => prefix + id);
    const current = await git(
      "git",
      [
        "--git-dir",
        dir,
        "for-each-ref",
        "--format=%(refname) %(objectname)",
        ...names,
      ],
      opts,
    );
    const byName = new Map(
      current.stdout
        .trimEnd()
        .split("\n")
        .filter(Boolean)
        .map((l) => l.split(" ") as [string, string]),
    );
    const lines = ids.map((oid, i) => {
      const ref = names[i]!;
      const existing = byName.get(ref);
      if (existing !== undefined && existing !== oid)
        throw new Error("immutable organization asset pin changed");
      return existing === undefined
        ? "create " + ref + " " + oid
        : "verify " + ref + " " + oid;
    });
    try {
      await new Promise<void>((resolve, reject) => {
        const child = execFile(
          "git",
          [
            "--git-dir",
            dir,
            "-c",
            "core.hooksPath=/dev/null",
            "update-ref",
            "--stdin",
          ],
          opts,
          (err) => (err ? reject(err) : resolve()),
        );
        child.stdin?.on("error", reject);
        child.stdin?.end(
          ["start", ...lines, "prepare", "commit", ""].join("\n"),
        );
      });
      return;
    } catch (err) {
      if (attempt !== 0) throw err;
    }
  }
}

// Portable restore and new records must resolve the exact content in the control plane's
// configured offline Git store. No path or remote supplied by a snapshot is consulted.
export async function checkRestoreObjects(
  cmd: unknown,
  gitDir = process.env.SOBOL_ORG_GIT_DIR,
) {
  if (
    !isRecord(cmd) ||
    (cmd.op !== "restore" &&
      cmd.op !== "put" &&
      cmd.op !== "reconcile" &&
      cmd.op !== "repin")
  )
    return;
  const entities =
    cmd.op === "restore" && isRecord(cmd.snapshot)
      ? cmd.snapshot.entities
      : [
          cmd.op === "reconcile"
            ? { refs: cmd.refs }
            : cmd.op === "repin"
              ? { refs: [cmd.ref] }
              : cmd.entity,
        ];
  if (!Array.isArray(entities)) throw new Error("invalid organization records");
  const roots = new Set<string>();
  for (const e of entities) {
    if (!isRecord(e) || !Array.isArray(e.refs ?? []))
      throw new Error("invalid organization records");
    for (const ref of (e.refs ?? []) as unknown[]) {
      if (
        !isRecord(ref) ||
        typeof ref.oid !== "string" ||
        !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(ref.oid)
      )
        throw new Error("invalid Git object");
      if (ref.kind === "workspace-tree") {
        if (!gitDir || !isAbsolute(gitDir))
          throw new Error("missing owner Git store");
        const type = await git(
          "git",
          ["--git-dir", gitDir, "cat-file", "-t", ref.oid],
          { env: offlineGitEnv(), timeout: 30_000 },
        );
        if (type.stdout.trim() !== "tree")
          throw new Error("workspace must be a real Git tree");
      }
      roots.add(ref.oid);
    }
  }
  if (roots.size === 0) return;
  if (!gitDir || !isAbsolute(gitDir))
    throw new Error("missing owner Git store");
  const env = offlineGitEnv();
  if (cmd.op === "restore") {
    const snapshot = cmd.snapshot;
    if (
      !isRecord(snapshot) ||
      typeof snapshot.digest !== "string" ||
      !/^[a-f0-9]{64}$/.test(snapshot.digest)
    )
      throw new Error("invalid checkpoint digest");
    const prefix = "refs/sobol/checkpoints/" + snapshot.digest + "/";
    const pins = await git(
      "git",
      [
        "--git-dir",
        gitDir,
        "for-each-ref",
        "--format=%(refname) %(objectname)",
        prefix,
      ],
      { env, timeout: 30_000, maxBuffer: 4 * 1024 * 1024 },
    );
    const protectedObjects = new Set(pins.stdout.trimEnd().split("\n"));
    for (const oid of roots)
      if (!protectedObjects.has(prefix + oid + " " + oid))
        throw new Error("missing portable checkpoint pin");
  }
  // Bound argv size. Any missing reachable tree/blob or corrupt object rejects the whole command.
  const ids = [...roots];
  for (let start = 0; start < ids.length; start += 128) {
    await git(
      "git",
      [
        "--git-dir",
        gitDir,
        "fsck",
        "--strict",
        "--no-reflogs",
        "--no-dangling",
        "--no-progress",
        ...ids.slice(start, start + 128),
      ],
      { env, timeout: 120_000, maxBuffer: 1024 * 1024 },
    );
    if (cmd.op !== "restore")
      await pinBatch(gitDir, ids.slice(start, start + 128));
  }
}
