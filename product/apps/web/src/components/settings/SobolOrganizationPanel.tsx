import {uuidV4Unsafe} from "effect/crypto/SecureRandom";
import {
  cloneElement,
  type ReactElement,
  useEffect,
  useRef,
  useState,
} from "react";
import type { SobolOwnerCommand } from "@t3tools/contracts";

type Operation = (
  command: SobolOwnerCommand,
) => Promise<Record<string, unknown>>;
type Row = Record<string, unknown>;
const rows = (value: unknown): Row[] =>
  Array.isArray(value)
    ? value.filter(
        (r): r is Row =>
          r !== null && typeof r === "object" && !Array.isArray(r),
      )
    : [];
const list = (value: unknown): string[] =>
  Array.isArray(value)
    ? value.filter((v): v is string => typeof v === "string")
    : [];
const levels = {
  organization: "Entire organization",
  subtree: "Organizational subtree",
  self: "One matryoshka",
  order: "One work order",
} as const;
const inputStyle =
  "min-h-8 min-w-0 rounded-md border border-input bg-background px-2 text-sm";
const buttonStyle =
  "min-h-8 rounded-md border border-input bg-background px-3 text-sm hover:bg-muted disabled:opacity-45 focus-visible:outline-2";
const identifier = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,39}$/;
function field(label: string, child: ReactElement<{ id?: string }>) {
  const id = "sobol-owner-" + label.toLowerCase().replaceAll(" ", "-");
  return (
    <div className="grid min-w-0 gap-1 text-xs font-medium">
      <label htmlFor={id}>{label}</label>
      {cloneElement(child, { id })}
    </div>
  );
}

export function SobolOrganizationPanel({ send }: { send: Operation }) {
  const [branches, setBranches] = useState<Row[]>([]),
    [points, setPoints] = useState<Row[]>([]);
  const [branch, setBranch] = useState(""),
    [level, setLevel] = useState<keyof typeof levels>("organization");
  const [rootChoice, setRoot] = useState(""),
    [at, setAt] = useState<number>(),
    [draft, setDraft] = useState("");
  const [viewIdentity, setViewIdentity] = useState("");
  const [catalogReload, reload] = useState(0),
    [fullResult, setFullResult] = useState<{ tag: string; data: Row } | null>(
      null,
    ),
    [all, setAll] = useState<Row[]>([]),
    [view, setView] = useState<Row | null>(null);
  const [selectedPoint, setPoint] = useState(""),
    [newName, setNewName] = useState(""),
    [other, setOther] = useState("");
  const [diff, setDiff] = useState<Row | null>(null),
    [note, setNote] = useState(""),
    [error, setError] = useState("");
  const [busy, setBusy] = useState(false),
    [loading, setLoading] = useState(false),
    [locating, setLocating] = useState(false);
  const [readOp, setReadOp] = useState<"view" | "replay">("view");
  const lock = useRef(false),
    pending = useRef<{ body: string; request: string } | null>(null);
  const scopes =
    level === "organization"
      ? []
      : all.filter((e) =>
          level === "order"
            ? e.kind === "order"
            : e.kind === "matryoshka" ||
              (level === "subtree" && e.kind === "organization"),
        );
  const root =
    level === "organization"
      ? undefined
      : String(
          (scopes.find((e) => e.key === rootChoice) ?? scopes[0])?.key ?? "",
        ) || undefined;
  const scope = level === "self" || level === "order" ? "self" : "subtree";
  const selected = { ...(root === undefined ? {} : { root }), scope } as const;
  const validScope = level === "organization" || !!root;
  const head = branches.find((b) => b.branch === branch)?.at;
  const expected = typeof view?.at === "number" ? view.at : undefined;
  const identity = JSON.stringify([branch, scope, root, at, readOp]);
  const live =
    viewIdentity === identity &&
    at === undefined &&
    draft === "" &&
    expected !== undefined &&
    head === expected &&
    validScope;
  const matching = points.filter(
    (p) =>
      p.branch === branch &&
      p.root === (root ?? null) &&
      p.scope === scope &&
      (at === undefined || p.at === at),
  );
  const checkpoint = String(
    (matching.find((p) => p.checkpoint === selectedPoint) ?? matching[0])
      ?.checkpoint ?? "",
  );
  const catalogTag = JSON.stringify([branch, at, catalogReload]);
  const spreadAt = at === undefined ? {} : { at };
  const paused = rows(view?.paused).some(
    (f) => f.root === (root ?? null) && f.scope === scope,
  );
  const guarded = busy || loading || locating;

  useEffect(() => {
    let active = true;
    setLocating(true);
    setError("");
    setView(null);
    setDiff(null);
    setAll([]);
    setPoints([]);
    setFullResult(null);
    void send({ op: "catalog", ...(branch ? { branch } : {}) })
      .then(async (cat) => {
        if (!active) return;
        const bs = rows(cat.branches);
        setBranches(bs);
        if (!branch && bs.length) {
          setBranch(String(bs[0]!.branch));
          return;
        }
        if (!branch) return;
        const full = await send({
          op: "view",
          branch,
          scope: "subtree",
          ...(at === undefined ? {} : { at }),
        });
        if (active) {
          setAll(rows(full.entities));
          setPoints(rows(cat.points));
          setFullResult({
            tag: JSON.stringify([branch, at, catalogReload]),
            data: full,
          });
        }
      })
      .catch(() => {
        if (active)
          setError("Could not load this revision from the local T3 service.");
      })
      .finally(() => {
        if (active) setLocating(false);
      });
    return () => {
      active = false;
    };
  }, [send, branch, at, catalogReload]);

  useEffect(() => {
    let active = true;
    if (!branch || !validScope || locating || fullResult?.tag !== catalogTag) {
      setView(null);
      setLoading(false);
      return;
    }
    if (root === undefined && readOp === "view") {
      setView(fullResult.data);
      setViewIdentity(JSON.stringify([branch, scope, root, at, readOp]));
      setLoading(false);
      return;
    }
    setLoading(true);
    setView(null);
    setDiff(null);
    void send({
      op: readOp,
      branch,
      scope,
      ...(root ? { root } : {}),
      ...(at === undefined ? {} : { at }),
    })
      .then((v) => {
        if (active) {
          setView(v);
          setViewIdentity(JSON.stringify([branch, scope, root, at, readOp]));
        }
      })
      .catch(() => {
        if (active) setError("Could not read this organizational scope.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [
    send,
    branch,
    scope,
    root,
    validScope,
    readOp,
    at,
    locating,
    catalogTag,
    fullResult,
  ]);

  function selectRevision(op: "view" | "replay") {
    if (
      draft !== "" &&
      (!/^\d+$/.test(draft) ||
        !Number.isSafeInteger(Number(draft)) ||
        Number(draft) > Number(head))
    ) {
      setError("Enter a revision from zero through the current branch head.");
      return;
    }
    setError("");
    setNote("");
    setReadOp(op);
    setAt(draft === "" ? undefined : Number(draft));
    reload((n) => n + 1);
  }
  function resetSelection(b: string) {
    setBranch(b);
    setAt(undefined);
    setDraft("");
    setRoot("");
    setPoint("");
    setDiff(null);
    setOther("");
    setNote("");
    setReadOp("view");
  }
  async function mutate(op: "pause" | "resume" | "checkpoint" | "fork") {
    if (
      lock.current ||
      guarded ||
      (!live && op !== "fork") ||
      (op === "fork" && (!checkpoint || !identifier.test(newName)))
    )
      return;
    lock.current = true;
    setBusy(true);
    setError("");
    setNote("");
    const base =
      op === "fork"
        ? ({ op, branch: newName, checkpoint } as const)
        : ({ op, branch, ...selected, expected: expected! } as const);
    const body = JSON.stringify(base);
    if (pending.current?.body !== body)
      pending.current = { body, request: uuidV4Unsafe() };
    try {
      const reply = await send({ ...base, request: pending.current.request });
      pending.current = null;
      if (op === "fork") {
        resetSelection(newName);
        setNewName("");
        setNote("Opened independent branch " + newName + ".");
      } else {
        if (op === "checkpoint") setPoint(String(reply.checkpoint));
        setNote(
          op === "checkpoint"
            ? "Saved checkpoint at revision " + reply.at + "."
            : op === "pause"
              ? "Paused the selected scope."
              : "Resumed the selected scope.",
        );
      }
      reload((n) => n + 1);
    } catch {
      setError(
        "The command was not confirmed. Retry it, or refresh to inspect the current head.",
      );
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  async function compare() {
    if (lock.current || guarded || !other) return;
    lock.current = true;
    setBusy(true);
    setError("");
    setNote("");
    try {
      setDiff(await send({ op: "compare", branch, other, ...spreadAt }));
    } catch {
      setError("Could not compare those branches.");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  return (
    <div
      className="grid gap-4 p-3 text-foreground"
      aria-label="Sobol organization history"
    >
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <fieldset disabled={busy} className="grid gap-3">
        <div className="grid gap-3 sm:grid-cols-2">
          {field(
            "Branch",
            <select
              className={inputStyle}
              value={branch}
              onChange={(e) => resetSelection(e.target.value)}
            >
              {!branches.length && <option value="">No branches</option>}
              {branches.map((b) => (
                <option key={String(b.branch)}>{String(b.branch)}</option>
              ))}
            </select>,
          )}
          {field(
            "Scope",
            <select
              className={inputStyle}
              value={level}
              onChange={(e) => {
                setLevel(e.target.value as keyof typeof levels);
                setRoot("");
                setPoint("");
                setNote("");
              }}
            >
              {Object.entries(levels).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>,
          )}
          {level !== "organization" &&
            field(
              "Scope root",
              <select
                className={inputStyle}
                value={root ?? ""}
                onChange={(e) => {
                  setRoot(e.target.value);
                  setPoint("");
                  setNote("");
                }}
              >
                {!scopes.length && (
                  <option value="">No matching records at this revision</option>
                )}
                {scopes.map((e) => (
                  <option key={String(e.key)}>{String(e.key)}</option>
                ))}
              </select>,
            )}
          {field(
            "Revision",
            <input
              className={inputStyle}
              inputMode="numeric"
              placeholder={
                head === undefined ? "Current head" : "Current head · " + head
              }
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />,
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            className={buttonStyle}
            type="button"
            disabled={!branch || guarded}
            onClick={() => selectRevision("view")}
          >
            View
          </button>
          <button
            className={buttonStyle}
            type="button"
            disabled={!branch || guarded}
            onClick={() => selectRevision("replay")}
          >
            Replay
          </button>
          <button
            className={buttonStyle}
            type="button"
            onClick={() => {
              setAt(undefined);
              setDraft("");
              setNote("");
              setReadOp("view");
              reload((n) => n + 1);
            }}
          >
            Refresh head
          </button>
        </div>
        {view && (
          <section
            aria-label="Historical state"
            className="grid gap-2 rounded-md border p-3"
          >
            <h3 className="text-sm font-semibold">
              {readOp === "replay" ? "Replayed" : "Viewing"} {branch} · revision{" "}
              {String(view.at)}
            </h3>
            <p className="text-xs text-muted-foreground">
              {rows(view.entities).length} records
              {paused ? " · selected scope paused" : ""}
            </p>
            <ul className="max-h-56 overflow-auto text-sm">
              {rows(view.entities).map((e) => (
                <li key={String(e.key)}>
                  <details>
                    <summary className="cursor-pointer py-1">
                      {String(e.key)} · {String(e.kind)}
                      {e.state ? " · " + String(e.state) : ""}
                    </summary>
                    <pre className="whitespace-pre-wrap break-all text-xs">
                      {JSON.stringify(e, null, 2)}
                    </pre>
                  </details>
                </li>
              ))}
            </ul>
          </section>
        )}
        <div className="flex flex-wrap gap-2">
          <button
            className={buttonStyle}
            type="button"
            disabled={guarded || !live || paused}
            onClick={() => void mutate("pause")}
          >
            Pause scope
          </button>
          <button
            className={buttonStyle}
            type="button"
            disabled={guarded || !live || !paused}
            onClick={() => void mutate("resume")}
          >
            Resume scope
          </button>
          <button
            className={buttonStyle}
            type="button"
            disabled={guarded || !live}
            onClick={() => void mutate("checkpoint")}
          >
            Create checkpoint
          </button>
        </div>
        <div className="grid gap-3 border-t pt-3 sm:grid-cols-2">
          {field(
            "Saved checkpoint",
            <select
              className={inputStyle}
              value={checkpoint}
              onChange={(e) => setPoint(e.target.value)}
            >
              {!matching.length && (
                <option value="">No checkpoint at this scope</option>
              )}
              {matching.map((p) => (
                <option key={String(p.checkpoint)} value={String(p.checkpoint)}>
                  Revision {String(p.at)} · {String(p.checkpoint).slice(0, 12)}
                </option>
              ))}
            </select>,
          )}
          {field(
            "New branch name",
            <input
              className={inputStyle}
              value={newName}
              maxLength={40}
              onChange={(e) => setNewName(e.target.value)}
            />,
          )}
        </div>
        <div>
          <button
            className={buttonStyle}
            type="button"
            disabled={
              guarded ||
              !checkpoint ||
              !identifier.test(newName) ||
              branches.some((b) => b.branch === newName)
            }
            onClick={() => void mutate("fork")}
          >
            Fork checkpoint
          </button>
        </div>
        <div className="grid gap-2 border-t pt-3 sm:grid-cols-2">
          {field(
            "Compare whole branch with",
            <select
              className={inputStyle}
              value={other}
              onChange={(e) => {
                setOther(e.target.value);
                setDiff(null);
              }}
            >
              <option value="">Choose another branch</option>
              {branches
                .filter((b) => b.branch !== branch)
                .map((b) => (
                  <option key={String(b.branch)}>{String(b.branch)}</option>
                ))}
            </select>,
          )}
          <div className="self-end">
            <button
              className={buttonStyle}
              type="button"
              disabled={guarded || !other}
              onClick={() => void compare()}
            >
              Compare branches
            </button>
          </div>
        </div>
      </fieldset>
      {diff && (
        <section
          aria-label="Branch comparison"
          className="grid gap-2 rounded-md border p-3 text-sm"
        >
          <h3 className="font-semibold">
            {String(diff.branch)} at {String(diff.at)} → {String(diff.other)} at{" "}
            {String(diff.otherAt)}
          </h3>
          {(["added", "changed", "removed"] as const).map((k) => (
            <p key={k}>
              {k} ({list(diff[k]).length}) {list(diff[k]).join(", ")}
            </p>
          ))}
        </section>
      )}
      <p role="status" className="text-sm text-muted-foreground">
        {guarded
          ? "Reading or updating local T3…"
          : note || (!branch ? "No branches in the local organization." : "")}
      </p>
    </div>
  );
}
