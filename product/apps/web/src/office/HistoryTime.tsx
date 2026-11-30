import { useEffect, useRef, useState } from "react";
import { checked, type Call, type Scope } from "./model";

export function HistoryTime({
  call,
  scope,
  openCut,
}: {
  call: Call;
  scope: Scope;
  openCut: (cut: number) => void;
}) {
  const [timestamp, setTimestamp] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const revision = useRef(0);
  useEffect(() => () => { revision.current += 1; }, []);

  async function resolveTime() {
    const current = ++revision.current;
    setError("");
    setPending(true);
    try {
      const recordedAt = new Date(timestamp + "Z").toISOString();
      const response = checked(await call("organization.get", {
        scope,
        readPoint: { mode: "time", branchId: scope.branchId, recordedAt, resolution: "at_or_before" },
        args: { includeInactive: true },
        page: { limit: 1 },
      }));
      if (current !== revision.current) return;
      const { branchId, commitSeq } = response.readPoint;
      if (branchId !== scope.branchId || !Number.isSafeInteger(commitSeq) || commitSeq < 0) {
        throw Error("Ответ относится к другому срезу");
      }
      openCut(commitSeq);
    } catch (cause) {
      if (current === revision.current) setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (current === revision.current) setPending(false);
    }
  }

  return (
    <form onSubmit={(event) => { event.preventDefault(); void resolveTime(); }}>
      <label>
        Время фиксации (UTC)
        <input type="datetime-local" step="0.001" required value={timestamp}
          onChange={(event) => {
            revision.current += 1;
            setPending(false);
            setError("");
            setTimestamp(event.target.value);
          }} />
      </label>
      <button disabled={pending}>Найти срез по времени</button>
      {error && <p role="alert">{error}</p>}
    </form>
  );
}
