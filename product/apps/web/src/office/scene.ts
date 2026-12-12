import { rooms, type Entity } from "./model";
export const elevation = 0.62;
export function project(x: number, y: number, z: number, angle: number) {
  const depth = x * Math.sin(angle) + z * Math.cos(angle);
  return [
    x * Math.cos(angle) - z * Math.sin(angle),
    y * Math.cos(elevation) - depth * Math.sin(elevation),
  ] as const;
}
/** Inverse of the camera projection on the workstation floor (world y = 0). */
export function floorPoint(horizontal: number, vertical: number, angle: number) {
  const depth = -vertical / Math.sin(elevation);
  return {
    x: horizontal * Math.cos(angle) + depth * Math.sin(angle),
    z: -horizontal * Math.sin(angle) + depth * Math.cos(angle),
  };
}
export function buildScene(
  entities: readonly Entity[],
  selected?: string,
  pixelsPerUnit = Infinity,
  positions = rooms(entities.map((e) => e.id)),
) {
  const byId = new Map(entities.map((e) => [e.id, e]));
  const data: number[] = [];
  const wood = [0.66, 0.47, 0.32],
    wall = [0.39, 0.53, 0.63],
    dark = [0.15, 0.19, 0.23],
    skin = [0.83, 0.66, 0.49],
    light = [0.8, 0.85, 0.87];
  for (const room of positions) {
    const entity = byId.get(room.id)!;
    const box = (
      x: number,
      y: number,
      z: number,
      w: number,
      h: number,
      d: number,
      color: number[],
    ) => {
      data.push(room.x + x, y, room.z + z, w, h, d, ...color);
    };
    box(
      0,
      -0.04,
      0,
      3.12,
      0.08,
      2.64,
      selected === entity.id ? [0.91, 0.73, 0.36] : [0.23, 0.32, 0.37],
    );
    const jacket =
      entity.executionState === "blocked" || entity.executionState === "failed"
        ? [0.91, 0.55, 0.26]
        : entity.executionState === "running" || entity.executionState === "active"
          ? [0.23, 0.72, 0.62]
          : [0.42, 0.54, 0.64];
    // At this projected size Claw3D's individual keys and joints occupy a fraction of one pixel.
    // Keep the workstation footprint, working surface and state-coloured occupant until zoomed in.
    if (pixelsPerUnit < 9 && selected !== entity.id) {
      box(0.27, 0.38, -0.19, 1.45, 0.15, 0.65, wood);
      if (entity.kind !== "organization") box(-0.35, 0.44, 0.54, 0.3, 0.86, 0.24, jacket);
      continue;
    }
    box(0, 0.26, -1.3, 3.12, 0.52, 0.06, wall);
    box(-1.53, 0.26, 0, 0.06, 0.52, 2.64, wall);
    box(0.27, 0.41, -0.19, 1.45, 0.1, 0.65, wood);
    for (const x of [-0.32, 0.85]) box(x, 0.2, -0.19, 0.1, 0.4, 0.51, dark);
    // Claw3D's kanban desk loadout with unit-box monitor, stand and keyboard.
    box(0.35, 0.54, -0.37, 0.08, 0.17, 0.09, dark);
    box(0.35, 0.72, -0.37, 0.49, 0.33, 0.065, dark);
    box(0.35, 0.72, -0.331, 0.42, 0.24, 0.016, [0.31, 0.68, 0.67]);
    // The two stacked boxes retain KeyboardModel's source dimensions and offset.
    box(0.36, 0.477, -0.04, 0.27, 0.022, 0.105, light);
    box(0.36, 0.495, -0.04, 0.23, 0.008, 0.08, dark);
    if (entity.kind === "organization") continue;
    // Standing AgentModel from the pinned Claw3D release. Convert its group-local
    // cuboids to the office instance buffer, preserving the joint offsets.
    function character(
      x: number,
      y: number,
      z: number,
      w: number,
      h: number,
      d: number,
      color: number[],
    ) {
      const scale = 1.7;
      box(
        -0.35 + x * scale,
        0.025 + y * scale,
        0.54 + z * scale,
        w * scale,
        h * scale,
        d * scale,
        color,
      );
    }
    for (const side of [-1, 1]) {
      character(side * 0.045, 0.1, 0, 0.07, 0.14, 0.08, dark);
      character(side * 0.045, 0.01, 0, 0.07, 0.05, 0.12, dark);
      character(side * 0.12, 0.2, 0, 0.06, 0.16, 0.06, jacket);
      character(side * 0.12, 0.11, 0, 0.05, 0.05, 0.05, skin);
    }
    character(0, 0.28, 0, 0.18, 0.2, 0.1, jacket);
    character(0, 0.39, 0, 0.07, 0.05, 0.07, skin);
    character(0, 0.47, 0, 0.16, 0.16, 0.14, skin);
    character(0, 0.555, 0, 0.17, 0.05, 0.15, dark);
  }
  return { positions, instances: new Float32Array(data) };
}
// The elevated orthographic camera sees only the top and two side planes.
// Batch the whole office by plane: three instances instead of one per box.
// Positions, depth and face shading still use the full-size 3D cuboids.
const vertex = `#version 300 es
layout(location=0) in vec3 center;
layout(location=1) in vec3 size;
layout(location=2) in vec3 color;
uniform vec2 pixelScale;
uniform vec2 cameraCenter;
uniform vec2 rotation;
uniform float depthScale;
flat out vec3 fill;
const vec2 corners[6] = vec2[6](vec2(-.5,-.5),vec2(-.5,.5),vec2(.5,.5),
                              vec2(-.5,-.5),vec2(.5,.5),vec2(.5,-.5));
void main(){
  vec2 q=corners[gl_VertexID%6];
  vec3 p;
  float shade;
  if(gl_InstanceID==0){
    p=vec3(q.x,.5,q.y);
    shade=1.;
  }else if(gl_InstanceID==1){
    bool positive=rotation.x>=0.;
    p=vec3(q,positive?.5:-.5);
    shade=positive?.9:.76;
  }else{
    bool positive=rotation.y>=0.;
    p=vec3(positive?.5:-.5,q);
    shade=positive?.82:.71;
  }
  vec3 v=center+p*size;
  float d=v.x*rotation.y+v.z*rotation.x;
  float x=v.x*rotation.x-v.z*rotation.y;
  float y=v.y*0.813878-d*0.581035;
  gl_Position=vec4((vec2(x,y)-cameraCenter)*pixelScale,-(v.y*0.581035+d*0.813878)*depthScale,1.0);
  fill=color*shade;
}`;
const fragment = `#version 300 es
precision mediump float;
flat in vec3 fill;
out vec4 rgba;
void main(){rgba=vec4(fill,1.0);}`;
export function renderer(gl: WebGL2RenderingContext) {
  const program = gl.createProgram(),
    instances = gl.createBuffer(),
    vao = gl.createVertexArray();
  const dispose = () => {
    gl.deleteVertexArray(vao);
    gl.deleteBuffer(instances);
    gl.deleteProgram(program);
  };
  if (!program || !instances || !vao) {
    dispose();
    throw Error("GPU memory");
  }
  try {
    for (const [kind, source] of [
      [gl.VERTEX_SHADER, vertex],
      [gl.FRAGMENT_SHADER, fragment],
    ] as const) {
      const shader = gl.createShader(kind);
      if (!shader) throw Error("WebGL shader");
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
        gl.deleteShader(shader);
        throw Error("WebGL compile");
      }
      gl.attachShader(program, shader);
      gl.deleteShader(shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw Error("WebGL link");
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, instances);
    for (let i = 0; i < 3; i++) {
      gl.enableVertexAttribArray(i);
      gl.vertexAttribPointer(i, 3, gl.FLOAT, false, 36, i * 12);
    }
  } catch (error) {
    dispose();
    throw error;
  }
  const pixels = gl.getUniformLocation(program, "pixelScale"),
    center = gl.getUniformLocation(program, "cameraCenter"),
    rotation = gl.getUniformLocation(program, "rotation"),
    depth = gl.getUniformLocation(program, "depthScale");
  let vertices = new Float32Array(0);
  return {
    update(data: Float32Array) {
      gl.bindBuffer(gl.ARRAY_BUFFER, instances);
      if (vertices.length !== data.length * 6) {
        vertices = new Float32Array(data.length * 6);
        gl.bufferData(gl.ARRAY_BUFFER, vertices.byteLength, gl.DYNAMIC_DRAW);
      }
      if (!data.length) return;
      let offset = 0;
      for (let box = 0; box < data.length; box += 9) {
        for (let vertex = 0; vertex < 6; vertex++) {
          for (let component = 0; component < 9; component++)
            vertices[offset++] = data[box + component]!;
        }
      }
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, vertices);
    },
    draw(
      width: number,
      height: number,
      scale: number,
      angle: number,
      extent: number,
      focusX = 0,
      focusZ = 0,
    ) {
      gl.viewport(0, 0, gl.drawingBufferWidth, gl.drawingBufferHeight);
      gl.clearColor(0.1, 0.14, 0.17, 1);
      gl.enable(gl.DEPTH_TEST);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.useProgram(program);
      gl.bindVertexArray(vao);
      gl.uniform2f(pixels, (2 * scale) / width, (2 * scale) / height);
      const sin = Math.sin(angle),
        cos = Math.cos(angle);
      gl.uniform2f(
        center,
        focusX * cos - focusZ * sin,
        -(focusX * sin + focusZ * cos) * Math.sin(elevation),
      );
      gl.uniform2f(rotation, cos, sin);
      gl.uniform1f(depth, 1 / extent);
      if (vertices.length) gl.drawArraysInstanced(gl.TRIANGLES, 0, vertices.length / 9, 3);
    },
    dispose,
  };
}
