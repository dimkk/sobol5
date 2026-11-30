import { createServer } from 'node:http';
import { readFileSync, renameSync, writeFileSync } from 'node:fs';

const [file, port] = process.argv.slice(2);
let hits = {};
try { hits = JSON.parse(readFileSync(file, 'utf8')); }
catch (error) { if (error.code !== 'ENOENT') throw error; }

const page = `<!doctype html><title>Shared canvas fixture</title><style>*{margin:0}canvas{display:block}</style>
<canvas width="320" height="120"></canvas><p id="status">Starting</p><script>
const player = localStorage.player ||= crypto.randomUUID();
const canvas = document.querySelector('canvas'), ctx = canvas.getContext('2d');
async function paint(hit) {
  const state = await (await fetch(hit ? '/hit/' + player : '/state', {method: hit ? 'POST' : 'GET'})).json();
  const count = Object.keys(state).length, total = Object.values(state).reduce((a,b)=>a+b,0);
  ctx.fillStyle = ['#35485c','#d1653c','#51845b'][Math.min(2,count)]; ctx.fillRect(0,0,320,120);
  ctx.fillStyle = '#fff'; ctx.font = '20px sans-serif'; ctx.fillText('Shared hits: '+total, 20,60);
  document.querySelector('#status').textContent = 'Player '+player+' | Players '+count+' | Hits '+total;
}
canvas.addEventListener('pointerdown', () => paint(true));
paint(false);
</script>`;
const server = createServer((req, res) => {
  if (req.method === 'GET' && req.url === '/') {
    res.writeHead(200, { 'content-type':'text/html', 'cache-control':'no-store' }); res.end(page); return;
  }
  const hit = /^\/hit\/([0-9a-f-]{36})$/.exec(req.url);
  if (hit && req.method === 'POST') {
    hits[hit[1]] = (hits[hit[1]] ?? 0) + 1;
    writeFileSync(file + '.tmp', JSON.stringify(hits)); renameSync(file + '.tmp', file);
  } else if (req.method !== 'GET' || req.url !== '/state') {
    res.writeHead(404); res.end(); return;
  }
  res.writeHead(200, {'content-type':'application/json','cache-control':'no-store'});
  res.end(JSON.stringify(hits));
});
server.listen(Number(port), '127.0.0.1', () => console.log(server.address().port));
process.stdin.resume();
process.stdin.on('end', () => { server.close(); server.closeAllConnections(); });
