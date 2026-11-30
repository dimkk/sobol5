import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { buildScene, project, renderer } from "./scene";
import type { Entity } from "./model";
export default function Space({
  entities,
  selected,
  select,
  fallback,
}: {
  entities: readonly Entity[];
  selected?: string | undefined;
  select: (id: string) => void;
  fallback: () => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null),
    gpu = useRef<ReturnType<typeof renderer> | null>(null);
  const [angle, rotate] = useState(Math.PI / 4),
    [zoom, setZoom] = useState(1),
    [size, resize] = useState({ w: 1, h: 1 });
  const scene = useMemo(() => buildScene(entities, selected), [entities, selected]);
  const extent = Math.max(3, ...scene.positions.map((p) => Math.hypot(p.x, p.z) + 2.5));
  const scale = ((Math.min(size.w, size.h) * 0.46) / extent) * zoom;
  const names = useMemo(() => new Map(entities.map((e) => [e.id, e.title])), [entities]);
  useLayoutEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const lost = (e: Event) => {
      e.preventDefault();
      fallback();
    };
    el.addEventListener("webglcontextlost", lost);
    let observer: ResizeObserver | undefined;
    try {
      const gl = el.getContext("webgl2", { antialias: true, alpha: false });
      if (!gl) throw Error("WebGL2");
      gpu.current = renderer(gl);
      const measure = () => {
        const box = el.getBoundingClientRect(),
          dpr = Math.min(2, window.devicePixelRatio || 1);
        el.width = Math.max(1, Math.round(box.width * dpr));
        el.height = Math.max(1, Math.round(box.height * dpr));
        resize({ w: Math.max(1, box.width), h: Math.max(1, box.height) });
      };
      observer = new ResizeObserver(measure);
      observer.observe(el);
      measure();
    } catch {
      fallback();
    }
    return () => {
      observer?.disconnect();
      el.removeEventListener("webglcontextlost", lost);
      gpu.current?.dispose();
      gpu.current = null;
    };
  }, [fallback]);
  useEffect(() => {
    gpu.current?.update(scene.instances);
  }, [scene]);
  useEffect(() => {
    gpu.current?.draw(size.w, size.h, scale, angle, extent + 3);
  }, [scene, size, scale, angle, extent]);
  return (
    <section aria-label="Пространство Claw3D">
      <div className="so-scene">
        <canvas ref={canvas} aria-label="Рабочие места матрёшек" />
        {scene.positions.map((p) => {
          const [x, y] = project(p.x, 0, p.z + 1, angle);
          return (
            <button
              type="button"
              className="so-pin"
              key={p.id}
              aria-pressed={p.id === selected}
              style={{ left: size.w / 2 + x * scale, top: size.h / 2 - y * scale }}
              title={p.id}
              onClick={() => select(p.id)}
            >
              {names.get(p.id)}
            </button>
          );
        })}
      </div>
      <div className="so-toolbar" aria-label="Камера">
        <button onClick={() => rotate((a) => a - Math.PI / 8)}>Повернуть влево</button>
        <button onClick={() => rotate((a) => a + Math.PI / 8)}>Повернуть вправо</button>
        <button aria-label="Приблизить" onClick={() => setZoom((z) => Math.min(3, z * 1.2))}>
          +
        </button>
        <button aria-label="Отдалить" onClick={() => setZoom((z) => Math.max(0.35, z / 1.2))}>
          −
        </button>
        <button
          onClick={() => {
            rotate(Math.PI / 4);
            setZoom(1);
          }}
        >
          Вписать
        </button>
      </div>
    </section>
  );
}
