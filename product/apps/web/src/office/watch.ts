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
  | { kind: "committed"; through: number }
  | { kind: "resnapshot" }
  | { kind: "incompatible"; detail: string };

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
        } else if (last && value.through > last.observedThrough) {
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
        const requiredAtStart = through;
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
        if (changedBinding) unsubscribe();
        if (page.observedThrough < requiredAtStart) {
          // A lagging replica cannot satisfy this invalidation. Reopen the authoritative snapshot.
          recover("Срез отстаёт от подтверждённой фиксации", true);
          return;
        }
        // A commit may have arrived after the read took its snapshot. Publish the complete
        // monotonic result and immediately fetch the newer cut on the existing subscription.
        dirty = page.observedThrough < through;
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
