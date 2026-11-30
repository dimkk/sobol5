import { rooms, type Entity } from "./model";
export const elevation = .62;
export function project(x:number,y:number,z:number,angle:number) {
  const depth = x*Math.sin(angle)+z*Math.cos(angle);
  return [x*Math.cos(angle)-z*Math.sin(angle),y*Math.cos(elevation)-depth*Math.sin(elevation)] as const;
}
export function buildScene(entities:readonly Entity[], selected?:string) {
  const positions=rooms(entities.map(e=>e.id)), byId=new Map(entities.map(e=>[e.id,e]));
  const data:number[]=[];
  const wood=[.66,.47,.32], wall=[.39,.53,.63], dark=[.15,.19,.23], skin=[.83,.66,.49], light=[.80,.85,.87];
  for(const room of positions) {
    const entity=byId.get(room.id)!;
    const box=(x:number,y:number,z:number,w:number,h:number,d:number,color:number[])=>{
      data.push(room.x+x,y,room.z+z,w,h,d,...color);
    };
    box(0,-.04,0,3.12,.08,2.64,selected===entity.id?[.91,.73,.36]:[.23,.32,.37]);
    box(0,.26,-1.30,3.12,.52,.06,wall);
    box(-1.53,.26,0,.06,.52,2.64,wall);
    box(.27,.41,-.19,1.45,.10,.65,wood);
    for (const x of [-.32,.85]) box(x,.20,-.19,.10,.40,.51,dark);
    // Claw3D's kanban desk loadout with unit-box monitor, stand and keyboard.
    box(.35,.54,-.37,.08,.17,.09,dark);
    box(.35,.72,-.37,.49,.33,.065,dark);
    box(.35,.72,-.331,.42,.24,.016,[.31,.68,.67]);
    box(.36,.477,-.04,.46,.027,.14,light);
    const jacket=entity.executionState==="blocked"||entity.executionState==="failed"?[.91,.55,.26]:
      entity.executionState==="running"||entity.executionState==="active"?[.23,.72,.62]:[.42,.54,.64];
    box(-.35,.17,.54,.37,.30,.34,dark); box(-.35,.43,.54,.39,.31,.30,jacket);
    box(-.35,.72,.54,.27,.26,.25,skin); box(-.35,.85,.53,.29,.075,.265,dark);
    box(-.35,.45,.81,.43,.47,.07,wall);
  }
  return {positions,instances:new Float32Array(data)};
}
const vertex=`#version 300 es
layout(location=0) in vec3 p;
layout(location=1) in float shade;
layout(location=2) in vec3 center;
layout(location=3) in vec3 size;
layout(location=4) in vec3 color;
uniform vec2 pixelScale;
uniform vec2 rotation;
uniform float depthScale;
out vec3 fill;
void main(){
  vec3 v=center+p*size;
  float d=v.x*rotation.y+v.z*rotation.x;
  float x=v.x*rotation.x-v.z*rotation.y;
  float y=v.y*0.813878-d*0.581035;
  gl_Position=vec4(x*pixelScale.x,y*pixelScale.y,-(v.y*0.581035+d*0.813878)*depthScale,1.0);
  fill=color*shade;
}`;
const fragment=`#version 300 es
precision mediump float;
in vec3 fill;
out vec4 rgba;
void main(){rgba=vec4(fill,1.0);}`;
function cube() {
  const data:number[]=[];
  for(const [face,shade] of [
    [[0,2,3,1],.76],[[4,5,7,6],.90],[[0,4,6,2],.71],
    [[1,3,7,5],.82],[[2,6,7,3],1],[[0,1,5,4],.65],
  ] as const) for(const i of [face[0],face[1],face[2],face[0],face[2],face[3]]) {
    data.push((i&1)-.5,((i>>1)&1)-.5,((i>>2)&1)-.5,shade);
  }
  return new Float32Array(data);
}
export function renderer(gl:WebGL2RenderingContext) {
  const program=gl.createProgram(), geometry=gl.createBuffer(), instances=gl.createBuffer(), vao=gl.createVertexArray();
  const dispose=()=>{gl.deleteVertexArray(vao);gl.deleteBuffer(instances);gl.deleteBuffer(geometry);gl.deleteProgram(program);};
  if(!program||!geometry||!instances||!vao) {dispose();throw Error("GPU memory");}
  try {
    for(const [kind,source] of [[gl.VERTEX_SHADER,vertex],[gl.FRAGMENT_SHADER,fragment]] as const){
      const shader=gl.createShader(kind);
      if(!shader) throw Error("WebGL shader");
      gl.shaderSource(shader,source);gl.compileShader(shader);
      if(!gl.getShaderParameter(shader,gl.COMPILE_STATUS)) {gl.deleteShader(shader);throw Error("WebGL compile");}
      gl.attachShader(program,shader);gl.deleteShader(shader);
    }
    gl.linkProgram(program);
    if(!gl.getProgramParameter(program,gl.LINK_STATUS)) throw Error("WebGL link");
    gl.bindVertexArray(vao);gl.bindBuffer(gl.ARRAY_BUFFER,geometry);gl.bufferData(gl.ARRAY_BUFFER,cube(),gl.STATIC_DRAW);
    for(const [i,n,offset] of [[0,3,0],[1,1,12]] as const){
      gl.enableVertexAttribArray(i);gl.vertexAttribPointer(i,n,gl.FLOAT,false,16,offset);
    }
    gl.bindBuffer(gl.ARRAY_BUFFER,instances);
    for(let i=2;i<=4;i++){
      gl.enableVertexAttribArray(i);gl.vertexAttribPointer(i,3,gl.FLOAT,false,36,(i-2)*12);gl.vertexAttribDivisor(i,1);
    }
  } catch(error){dispose();throw error;}
  const pixels=gl.getUniformLocation(program,"pixelScale"), rotation=gl.getUniformLocation(program,"rotation"), depth=gl.getUniformLocation(program,"depthScale");
  let count=0;
  return {
    update(data:Float32Array){gl.bindBuffer(gl.ARRAY_BUFFER,instances);gl.bufferData(gl.ARRAY_BUFFER,data,gl.DYNAMIC_DRAW);count=data.length/9;},
    draw(width:number,height:number,scale:number,angle:number,extent:number){
      gl.viewport(0,0,gl.drawingBufferWidth,gl.drawingBufferHeight);
      gl.clearColor(.10,.14,.17,1);gl.enable(gl.DEPTH_TEST);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
      gl.useProgram(program);gl.bindVertexArray(vao);
      gl.uniform2f(pixels,2*scale/width,2*scale/height);gl.uniform2f(rotation,Math.cos(angle),Math.sin(angle));gl.uniform1f(depth,1/extent);
      gl.drawArraysInstanced(gl.TRIANGLES,0,36,count);
    },dispose,
  };
}
