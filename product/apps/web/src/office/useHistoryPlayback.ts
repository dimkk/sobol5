import { useEffect, useEffectEvent, useState } from "react";

export const historySpeeds = [0.5, 1, 2, 4, 10] as const;

export function useHistoryPlayback(
  cut: number | undefined,
  renderedCut: number | undefined,
  blocked: boolean,
  openCut: (cut: number) => void,
) {
  const [speed, setSpeed] = useState(1);
  const [frames, setFrames] = useState<readonly number[]>([]);
  const [target, next] = frames;
  const advance = useEffectEvent((position: number) => {
    setFrames((pending) => pending.slice(1));
    openCut(position);
  });

  useEffect(() => {
    if (target === undefined) return;
    if (blocked) {
      setFrames([]);
      return;
    }
    // Navigation and the authorized fixed snapshot complete independently.
    if (cut !== target || renderedCut !== target) return;
    if (next === undefined) {
      setFrames([]);
      return;
    }
    const timer = setTimeout(() => advance(next), 1000 / speed);
    return () => clearTimeout(timer);
  }, [target, next, cut, renderedCut, blocked, speed]);

  function start(points: readonly number[]) {
    if (points.length < 2) return;
    setFrames(points);
    openCut(points[0]!);
  }
  return { speed, setSpeed, playing: target !== undefined, start, stop: () => setFrames([]) };
}
