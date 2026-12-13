type ObservedProjection = {
  observedThrough: number;
  capabilities: { serverEpoch: string; bindingEpoch: number; grantEpoch: number };
};

export type FeedCursor = {
  afterCommitSeq: number;
  serverEpoch: string;
  grantEpoch: number;
  bindingEpoch: number;
};
export type Signal =
  | { kind: "committed"; through: number; projectionHead?: number }
  | { kind: "resnapshot" }
  | { kind: "incompatible"; detail: string };

// A cursor pins event pagination. Coverage can already describe a newer head
// in the same authorized transaction. Use it only to request a fresh projection.
export function pageSignal(
  through: number,
  cut: number,
  history: { available: boolean; firstCommitSeq: number | null; lastCommitSeq: number | null },
): Signal {
  if (!Number.isSafeInteger(through) || !Number.isSafeInteger(cut) || through < 0 || through > cut)
    return { kind: "incompatible", detail: "Некорректная граница страницы событий" };
  const { firstCommitSeq: first, lastCommitSeq: head } = history;
  if (
    history.available &&
    first !== null &&
    Number.isSafeInteger(first) &&
    first >= 0 &&
    first <= cut &&
    head !== null &&
    Number.isSafeInteger(head) &&
    head >= cut &&
    head > through
  )
    return { kind: "committed", through, projectionHead: head };
  return { kind: "committed", through };
}

export type Observe = (
  cursor: () => FeedCursor,
  signal: (value: Signal) => void,
  disconnected: (failure: unknown) => void,
) => () => void;

/** Frames invalidate projections. Only a complete, current-authorized page set advances the cursor. */
export function watchOffice<Page extends ObservedProjection>(
  read: (previous: Page | null, active: () => boolean) => Promise<Page>,
  observe: Observe,
  show: (page: Page) => void,
  clear: (failure: string) => void,
) {
  let active = true;
  let reading = false;
  let dirty = true;
  let last: Page | null = null;
  let stop: (() => void) | undefined;
  let retry: ReturnType<typeof setTimeout> | undefined;
  let epoch = 0;
  let through = 0;
  let hinted = 0;
  let delay = 250;

  function unsubscribe() {
    epoch++;
    const cleanup = stop;
    stop = undefined;
    cleanup?.();
  }

  function recover(reason: unknown, reconnect: boolean) {
    if (!active) return;
    unsubscribe();
    last = null;
    through = 0;
    hinted = 0;
    dirty = false;
    clear(String(reason));
    clearTimeout(retry);
    if (reconnect) {
      retry = setTimeout(() => {
        dirty = true;
        void drain();
      }, delay);
      delay = Math.min(4000, delay * 2);
    }
  }

  function connect() {
    if (!active || stop || !last) return;
    const subscriptionEpoch = epoch;
    const cursor = (): FeedCursor => {
      if (!last) throw Error("Поток требует нового среза");
      return {
        afterCommitSeq: last.observedThrough,
        serverEpoch: last.capabilities.serverEpoch,
        grantEpoch: last.capabilities.grantEpoch,
        bindingEpoch: last.capabilities.bindingEpoch,
      };
    };
    const cleanup = observe(
      cursor,
      (value) => {
        if (!active || epoch !== subscriptionEpoch) return;
        if (value.kind === "incompatible") {
          recover(value.detail, false);
        } else if (value.kind === "resnapshot") {
          recover("Поток изменился. Чтение нового среза…", true);
        } else if (last) {
          const head = value.projectionHead ?? 0;
          if (
            value.through <= last.observedThrough &&
            head <= Math.max(hinted, last.observedThrough)
          )
            return;
          hinted = Math.max(hinted, head);
          through = Math.max(through, value.through);
          dirty = true;
          void drain();
        }
      },
      (error) => {
        if (active && epoch === subscriptionEpoch) recover(error, true);
      },
    );
    if (active && epoch === subscriptionEpoch) stop = cleanup;
    else cleanup();
  }

  async function drain() {
    if (reading || !active) return;
    reading = true;
    try {
      while (active && dirty) {
        dirty = false;
        const requestEpoch = epoch;
        const requiredAtStart = Math.max(through, last?.observedThrough ?? 0);
        const hintAtStart = hinted;
        const current = () => active && epoch === requestEpoch;
        let page: Page;
        try {
          page = await read(last, current);
        } catch (error) {
          if (!current()) continue;
          throw error;
        }
        if (!current()) continue;
        const changedBinding =
          last &&
          (last.capabilities.grantEpoch !== page.capabilities.grantEpoch ||
            last.capabilities.bindingEpoch !== page.capabilities.bindingEpoch ||
            last.capabilities.serverEpoch !== page.capabilities.serverEpoch);
        if (changedBinding) {
          hinted = 0;
          unsubscribe();
        }
        if (page.observedThrough < requiredAtStart) {
          // A lagging replica cannot satisfy this invalidation. Reopen the authoritative snapshot.
          recover("Срез отстаёт от подтверждённой фиксации", true);
          return;
        }
        // A commit may have arrived after the read took its snapshot. Publish the complete
        // monotonic result and immediately fetch the newer cut on the existing subscription.
        // A hint can schedule one read. Only actual deliveries raise the floor.
        // An unchanged hint cannot keep a lagging connection in a tight loop.
        dirty =
          page.observedThrough < through || (hinted > hintAtStart && page.observedThrough < hinted);
        last = page;
        show(page);
        delay = 250;
        connect();
      }
    } catch (e) {
      if (active) recover(e, true);
    } finally {
      reading = false;
    }
  }
  void drain();
  return () => {
    active = false;
    clearTimeout(retry);
    unsubscribe();
  };
}
