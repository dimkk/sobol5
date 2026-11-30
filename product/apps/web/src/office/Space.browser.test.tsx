import { expect, it, vi } from "vite-plus/test";
import { render } from "../../test/render";
import {rooms,type Entity} from "./model";
import Space from "./Space";
import { buildScene, renderer, project } from "./scene";
import "./office.css";

const idle: Entity = {
  id: "m-idle",
  originId: "origin-12",
  kind: "matryoshka",
  parentId: "room-1",
  role: "worker",
  title: "Архивист",
  executionState: "idle",
  stateEvidenceRef: null,
  modelId: null,
  runtimeId: null,
  nativeSessionId: null,
  activeWorkOrderId: null,
};
it("draws real workstation geometry and frees its GL resources", () => {
  const canvas = document.createElement("canvas");
  canvas.width = 128;
  canvas.height = 128;
  const gl = canvas.getContext("webgl2");
  expect(gl).toBeTruthy();
  const scene = renderer(gl!);
  try {
    scene.update(buildScene([idle], idle.id).instances);
    scene.draw(128, 128, 22, Math.PI / 4, 10);
    const pixels = new Uint8Array(128 * 128 * 4);
    gl!.readPixels(0, 0, 128, 128, gl!.RGBA, gl!.UNSIGNED_BYTE, pixels);
    let occupied = 0;
    for (let i = 0; i < pixels.length; i += 4)
      if (pixels[i]! > 80 && pixels[i + 1]! > 65) occupied++;
    expect(occupied).toBeGreaterThan(100);
    expect(gl!.getError()).toBe(gl!.NO_ERROR);
  } finally {
    scene.dispose();
  }
  expect(gl!.getError()).toBe(gl!.NO_ERROR);
});
it("selects the inactive identity from the spatial view and reports actual context loss", async () => {
  const select = vi.fn(),
    fallback = vi.fn();
  await using screen = await render(
    <Space entities={[idle]} selected={idle.id} select={select} fallback={fallback} />,
  );
  const pin = screen.getByRole("button", { name: "Архивист" });
  await expect.element(pin).toHaveAttribute("aria-pressed", "true");
  await pin.click();
  expect(select).toHaveBeenCalledWith("m-idle");
  expect(fallback).not.toHaveBeenCalled();
  const canvas = document.querySelector<HTMLCanvasElement>(
    "canvas[aria-label='Рабочие места матрёшек']",
  )!;
  const ext = canvas.getContext("webgl2")!.getExtension("WEBGL_lose_context");
  expect(ext).toBeTruthy();
  ext!.loseContext();
  await expect.poll(() => fallback.mock.calls.length).toBe(1);
});

it("selects an unlabelled workstation through its real canvas floor in a dense office",async()=>{
  const entities=Array.from({length:100},(_,i)=>({...idle,id:"m-"+i,title:"Место "+i}));
  const select=vi.fn(),fallback=vi.fn();
  await using screen=await render(<div className="sobol-office"><Space entities={entities} select={select} fallback={fallback}/></div>);
  const surface=screen.getByLabelText("Рабочие места матрёшек");
  const canvas=document.querySelector<HTMLCanvasElement>("canvas[aria-label='Рабочие места матрёшек']")!;
  await expect.poll(()=>canvas.width).toBeGreaterThan(1);
  const rect=canvas.getBoundingClientRect();
  const scene=buildScene(entities);
  const extent=Math.max(3,...scene.positions.map(p=>Math.hypot(p.x,p.z)+2.5));
  const scale=Math.min(rect.width,rect.height)*0.46/extent;
  const target=scene.positions[54]!;
  const [x,y]=project(target.x,0,target.z,Math.PI/4);
  await surface.click({position:{x:rect.width/2+x*scale,y:rect.height/2-y*scale}});
  expect(select).toHaveBeenCalledWith(target.id);
  expect(fallback).not.toHaveBeenCalled();
});

it("profiles a 500-workstation GL framebuffer with real pixel readback at 960 × 540",async()=>{
  const width=960,height=540;
  const surface=document.createElement("canvas");surface.width=width;surface.height=height;
  const gl=surface.getContext("webgl2",{antialias:true,alpha:false});expect(gl).toBeTruthy();
  const context=gl!,driver=renderer(context);
  try{
    const workers=Array.from({length:500},(_,i)=>({...idle,id:"fixture-"+i,title:"Рабочее место "+i}));
    const positions=rooms(workers.map(w=>w.id));
    const extent=Math.max(3,...positions.map(p=>Math.hypot(p.x,p.z)+2.5));
    const scale=Math.min(width,height)*.46/extent;
    const scene=buildScene(workers,undefined,scale,positions);
    expect(scene.positions).toHaveLength(500);
    expect(buildScene(workers,undefined,scale*4,positions).instances.length).toBeGreaterThan(scene.instances.length);
    driver.update(scene.instances);
    const frame=()=>new Promise<number>(resolve=>requestAnimationFrame(resolve));
    const intervals:number[]=[],costs:number[]=[],pixel=new Uint8Array(4);
    let last=0;
    for(let n=0;n<40;n++){
      const tick=await frame(),before=performance.now();
      driver.draw(width,height,scale,Math.PI/4+n*.006,extent+3);
      context.readPixels(width/2,height/2,1,1,context.RGBA,context.UNSIGNED_BYTE,pixel);
      if(n>=4){intervals.push(tick-last);costs.push(performance.now()-before);}
      last=tick;
    }
    expect(context.getError()).toBe(context.NO_ERROR);
    function measure(values:number[]){
      const sorted=[...values].sort((a,b)=>a-b),p=(n:number)=>sorted[Math.ceil(values.length*n)-1];
      return {samples:values.length,p50:p(.50),p95:p(.95),p99:p(.99),max:sorted.at(-1)};
    }
    const ext=context.getExtension("WEBGL_debug_renderer_info");
    const measuredFps=1000*intervals.length/intervals.reduce((sum,v)=>sum+v,0);
    console.info("SOBOL_OFFICE_GL_PROFILE "+JSON.stringify({profile:"component",seed:4387,width,height,deviceScaleFactor:devicePixelRatio,workers:workers.length,
      instances:scene.instances.length/9,renderer:context.getParameter(ext?ext.UNMASKED_RENDERER_WEBGL:context.RENDERER),
      userAgent:navigator.userAgent,cpuThreads:navigator.hardwareConcurrency,clock:"performance.now",frameMs:measure(intervals),
      gpuSynchronizedDrawMs:measure(costs),measuredFps,targetFps:30}));
    expect(measuredFps).toBeGreaterThanOrEqual(30);
  }finally{driver.dispose();context.getExtension("WEBGL_lose_context")?.loseContext();}
},30000);
