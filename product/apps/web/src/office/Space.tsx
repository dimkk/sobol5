import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { buildScene, project, floorPoint, renderer } from "./scene";
import license from "./Claw3D.LICENSE?raw";
import provenance from "./claw3d-source.json";
import { rooms, type Entity } from "./model";
const cameraViews = new Map<string, {angle:number;zoom:number;focus:{x:number;z:number}}>();
export default function Space({
  cameraKey,
  entities,
  selected,
  select,
  fallback,
}: {
  entities: readonly Entity[];
  cameraKey?: string | undefined;
  selected?: string | undefined;
  select: (id: string) => void;
  fallback: () => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null),
    gpu = useRef<ReturnType<typeof renderer> | null>(null);
  const [angle, rotate] = useState(()=> cameraViews.get(cameraKey ?? '')?.angle ?? Math.PI / 4),
    [zoom, setZoom] = useState(()=> cameraViews.get(cameraKey ?? '')?.zoom ?? 1),
    [size, resize] = useState({ w: 1, h: 1 });
  const [focus,setFocus] = useState(()=>cameraViews.get(cameraKey ?? "")?.focus ?? {x:0,z:0});
  const gesture=useRef<{id:number;px:number;py:number;focus:{x:number;z:number};dragged:boolean}|null>(null);
  useEffect(()=>{
    if(!cameraKey) return;
    cameraViews.delete(cameraKey);
    cameraViews.set(cameraKey,{angle,zoom,focus});
    if(cameraViews.size>64) cameraViews.delete(cameraViews.keys().next().value!);
  },[cameraKey,angle,zoom,focus]);
  const positions=useMemo(()=>rooms(entities.map(e=>e.id)),[entities]);
  const extent=useMemo(()=>Math.max(3,...positions.map(p=>Math.hypot(p.x,p.z)+2.5)),[positions]);
  const scale = ((Math.min(size.w, size.h) * 0.46) / extent) * zoom;
  const detail=scale<9?0:Infinity;
  const scene=useMemo(()=>buildScene(entities,selected,detail,positions),[entities,selected,detail,positions]);
  const [cameraX,cameraY]=project(focus.x,0,focus.z,angle);
  const labelled=scene.positions.filter(p=>scene.positions.length<=4 || scale>=36 || p.id===selected);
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
    gpu.current?.draw(size.w, size.h, scale, angle, extent + 3,focus.x,focus.z);
  }, [scene, size, scale, angle, extent,focus]);
  return (
    <section aria-label="Пространство Claw3D">
      <div className="so-scene">
        <canvas ref={canvas} tabIndex={0} aria-label="Рабочие места матрёшек" title="Выбрать рабочее место щелчком. Переместить камеру перетаскиванием или стрелками."
          onKeyDown={e=>{
            const move:Record<string,[number,number]>={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,1],ArrowDown:[0,-1]};
            const direction=move[e.key];
            if(!direction)return;
            e.preventDefault();
            const delta=floorPoint(direction[0]*40/scale,direction[1]*40/scale,angle);
            setFocus(p=>({x:Math.max(-extent,Math.min(extent,p.x+delta.x)),z:Math.max(-extent,Math.min(extent,p.z+delta.z))}));
          }}
          onPointerDown={e=>{
            if(e.button!==0)return;
            e.currentTarget.setPointerCapture(e.pointerId);
            gesture.current={id:e.pointerId,px:e.clientX,py:e.clientY,focus,dragged:false};
          }}
          onPointerMove={e=>{
            const move=gesture.current;if(!move||move.id!==e.pointerId)return;
            const dx=e.clientX-move.px,dy=e.clientY-move.py;
            if(!move.dragged&&Math.hypot(dx,dy)<=4)return;
            move.dragged=true;
            const delta=floorPoint(dx/scale,-dy/scale,angle);
            setFocus({x:Math.max(-extent,Math.min(extent,move.focus.x-delta.x)),z:Math.max(-extent,Math.min(extent,move.focus.z-delta.z))});
          }}
          onPointerCancel={()=>{gesture.current=null;}}
          onPointerUp={e=>{
            const move=gesture.current;if(!move||move.id!==e.pointerId)return;
            gesture.current=null;
            if(move.dragged)return;
            const rect=e.currentTarget.getBoundingClientRect();
            const delta=floorPoint((e.clientX-rect.left-size.w/2)/scale,-(e.clientY-rect.top-size.h/2)/scale,angle);
            const hit=scene.positions.find(p=>Math.abs(p.x-focus.x-delta.x)<=1.56&&Math.abs(p.z-focus.z-delta.z)<=1.32);
            if(hit)select(hit.id);
          }}
        />
        {labelled.map((p) => {
          const [x, y] = project(p.x, 0, p.z + 1, angle);
          return (
            <button
              type="button"
              className="so-pin"
              key={p.id}
              aria-pressed={p.id === selected}
              style={{ left: size.w / 2 + (x-cameraX) * scale, top: size.h / 2 - (y-cameraY) * scale }}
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
        <button aria-label="Приблизить" onClick={() => setZoom((z) => Math.min(24, z * 1.5))}>
          +
        </button>
        <button aria-label="Отдалить" onClick={() => setZoom((z) => Math.max(0.35, z / 1.5))}>
          −
        </button>
        {selected&&<button onClick={()=>{
          const room=scene.positions.find(p=>p.id===selected);
          if(room){setFocus({x:room.x,z:room.z});setZoom(z=>Math.max(z,Math.min(24,extent/4)));}
        }}>К выбранному месту</button>}
        <button
          onClick={() => {
            rotate(Math.PI / 4);
            setZoom(1);setFocus({x:0,z:0});
          }}
        >
          Вписать
        </button>
      </div>
      <details><summary>Claw3D · MIT</summary><p>{provenance.source} · {provenance.commit}</p><pre>{license}</pre></details>
    </section>
  );
}
