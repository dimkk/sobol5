import { expect, it, vi } from "vite-plus/test";
import { pageSignal, watchOffice, type Observe, type FeedCursor, type Signal } from "./watch";

const projection = (observedThrough: number, grantEpoch = 2) => ({
  observedThrough,
  capabilities: { serverEpoch: "host", bindingEpoch: 1, grantEpoch },
});
type Projection = ReturnType<typeof projection>;
function observer() {
  let active: {
    cursor: () => FeedCursor;
    signal: (s: Signal) => void;
    disconnect: (e: unknown) => void;
  } | null = null;
  const open: Observe = (cursor, signal, disconnect) => {
    active = { cursor, signal, disconnect };
    return () => {
      active = null;
    };
  };
  return {
    open,
    current: () => {
      if (!active) throw Error("not observing");
      return active;
    },
  };
}
it("publishes complete projections and reopens from the last applied cut during an in-flight invalidation", async () => {
  const first = Promise.withResolvers<Projection>(),
    second = Promise.withResolvers<Projection>();
  const read = vi
    .fn()
    .mockImplementationOnce(() => first.promise)
    .mockImplementationOnce(() => second.promise);
  const bridge = observer(),
    shown = vi.fn(),
    cleared = vi.fn();
  const stop = watchOffice(read, bridge.open, shown, cleared);
  first.resolve(projection(40));
  await first.promise;
  expect(bridge.current().cursor().afterCommitSeq).toBe(40);
  bridge.current().signal({ kind: "committed", through: 42 });
  bridge.current().signal({ kind: "committed", through: 43 });
  expect(read).toHaveBeenCalledTimes(2);
  expect(shown.mock.calls.map((c) => c[0].observedThrough)).toEqual([40]);
  expect(bridge.current().cursor().afterCommitSeq).toBe(40);
  second.resolve(projection(43));
  await second.promise;
  expect(bridge.current().cursor().afterCommitSeq).toBe(43);
  expect(shown.mock.calls.map((c) => c[0].observedThrough)).toEqual([40, 43]);
  bridge.current().signal({ kind: "committed", through: 42 });
  stop();
  expect(cleared).not.toHaveBeenCalled();
});
it("drops old scope responses after cancellation, and invalidates immediately on epoch or policy reset", async () => {
  const first = Promise.withResolvers<Projection>(),
    later = Promise.withResolvers<Projection>();
  const bridge = observer(),
    shown = vi.fn(),
    cleared = vi.fn();
  const read = vi
    .fn()
    .mockImplementationOnce(() => first.promise)
    .mockImplementationOnce(() => later.promise);
  const stop = watchOffice(read, bridge.open, shown, cleared);
  first.resolve(projection(1));
  await first.promise;
  const old = bridge.current();
  old.signal({ kind: "committed", through: 2 });
  old.signal({ kind: "resnapshot" });
  expect(cleared).toHaveBeenCalledOnce();
  expect(() => bridge.current()).toThrow();
  stop();
  later.resolve(projection(2));
  await later.promise;
  expect(shown.mock.calls.map((c) => c[0].observedThrough)).toEqual([1]);
});

it("keeps an incompatible feed closed if its discarded snapshot later throws", async () => {
  vi.useFakeTimers();
  try {
    const first = Promise.withResolvers<Projection>(),
      late = Promise.withResolvers<Projection>();
    const read = vi
      .fn()
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(() => late.promise);
    const bridge = observer(),
      shown = vi.fn(),
      cleared = vi.fn();
    const stop = watchOffice(read, bridge.open, shown, cleared);
    first.resolve(projection(1));
    await first.promise;
    const old = bridge.current();
    old.signal({ kind: "committed", through: 2 });
    old.signal({ kind: "incompatible", detail: "unsupported" });
    late.reject(Error("cancelled"));
    await late.promise.catch(() => {});
    await vi.advanceTimersByTimeAsync(5000);
    expect(read).toHaveBeenCalledTimes(2);
    expect(cleared).toHaveBeenCalledExactlyOnceWith("unsupported");
    stop();
  } finally {
    vi.useRealTimers();
  }
});

it("catches up a moving commit head without clearing valid in-flight projections or dropping its stream", async () => {
  const first = Promise.withResolvers<Projection>(),
    middle = Promise.withResolvers<Projection>(),
    last = Promise.withResolvers<Projection>();
  const read = vi
    .fn()
    .mockReturnValueOnce(first.promise)
    .mockReturnValueOnce(middle.promise)
    .mockReturnValueOnce(last.promise);
  const bus = observer(),
    shown = vi.fn(),
    cleared = vi.fn();
  const stop = watchOffice(read, bus.open, shown, cleared);
  first.resolve(projection(20));
  await first.promise;
  const feed = bus.current();
  feed.signal({ kind: "committed", through: 21 });
  feed.signal({ kind: "committed", through: 22 });
  middle.resolve(projection(21));
  await middle.promise;
  expect(read).toHaveBeenCalledTimes(3);
  expect(bus.current()).toBe(feed);
  expect(shown.mock.calls.map((call) => call[0].observedThrough)).toEqual([20, 21]);
  last.resolve(projection(22));
  await last.promise;
  stop();
  expect(shown.mock.calls.map((call) => call[0].observedThrough)).toEqual([20, 21, 22]);
  expect(cleared).not.toHaveBeenCalled();
});

it("uses a newer coverage head on an old page without acknowledging that head", async () => {
  const base = Promise.withResolvers<Projection>();
  const fresh = Promise.withResolvers<Projection>();
  const newer = Promise.withResolvers<Projection>();
  const read = vi
    .fn()
    .mockReturnValueOnce(base.promise)
    .mockReturnValueOnce(fresh.promise)
    .mockReturnValueOnce(newer.promise);
  const bus = observer(),
    shown = vi.fn(),
    clear = vi.fn();
  const stop = watchOffice(read, bus.open, shown, clear);
  base.resolve(projection(100));
  await base.promise;
  const feed = bus.current();
  const page = (head: number) =>
    pageSignal(18, 75, { available: true, firstCommitSeq: 1, lastCommitSeq: head });
  feed.signal(page(95));
  expect(read).toHaveBeenCalledTimes(1);
  expect(page(145)).toEqual({ kind: "committed", through: 18, projectionHead: 145 });
  feed.signal(page(145));
  feed.signal(page(150));
  expect(read).toHaveBeenCalledTimes(2);
  expect(feed.cursor().afterCommitSeq).toBe(100);
  fresh.resolve(projection(147));
  await fresh.promise;
  expect(feed.cursor().afterCommitSeq).toBe(147);
  expect(read).toHaveBeenCalledTimes(3);
  newer.resolve(projection(149));
  await newer.promise;
  feed.signal(page(150));
  expect(read).toHaveBeenCalledTimes(3);
  expect(shown.mock.calls.map(([p]) => p.observedThrough)).toEqual([100, 147, 149]);
  expect(feed.cursor().afterCommitSeq).toBe(149);
  expect(clear).not.toHaveBeenCalled();
  stop();
});

it("ignores inconsistent optional coverage but refuses an impossible event cursor", () => {
  const history = { available: true, firstCommitSeq: 1, lastCommitSeq: 150 };
  for (const change of [
    { available: false },
    { firstCommitSeq: null },
    { firstCommitSeq: 76 },
    { lastCommitSeq: null },
    { lastCommitSeq: 74 },
    { lastCommitSeq: 90.5 },
    { lastCommitSeq: Number.MAX_SAFE_INTEGER + 1 },
  ])
    expect(pageSignal(18, 75, { ...history, ...change })).toEqual({
      kind: "committed",
      through: 18,
    });
  expect(pageSignal(76, 75, history).kind).toBe("incompatible");
  expect(pageSignal(-1, 75, history).kind).toBe("incompatible");
});
