"""Check image-conditioned tool calls on pinned local weights; no remote inference."""
import argparse
import base64
import hashlib
import json
import secrets
import socket
import struct
import subprocess
import sys
import time
import urllib.request
import zlib
from pathlib import Path
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("assets",type=Path,help="directory created by prepare.sh")
parser.add_argument("output",type=Path,help="new output directory")
args=parser.parse_args()
here=args.assets.resolve()
args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
engine=here/'runtime'/'llama-server'
model=here/'Qwen3VL-2B-Instruct-Q4_K_M.gguf'
projection=here/'mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf'
alias='qwen3-vl-2b-instruct-q4km'
colors={'blue':(7,29,220),'green':(9,211,25),'red':(235,7,14)}
def png(rgb):
    def chunk(tag,data):
        return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
    raw=(b'\0'+bytes(rgb)*224)*224
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',224,224,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(raw))+chunk(b'IEND',b'')
with socket.socket() as s:
    s.bind(('127.0.0.1',0)); port=s.getsockname()[1]
url=f'http://127.0.0.1:{port}'
http=urllib.request.build_opener(urllib.request.ProxyHandler({}))
rows=[]
with open(args.output/'visual-server.log','wb') as log:
    proc=subprocess.Popen([str(engine),'--host','127.0.0.1','--port',str(port),'--model',str(model),'--mmproj',str(projection),'--alias',alias,'--threads','3','--threads-batch','3','--ctx-size','12288','--parallel','1','--jinja'],stdout=log,stderr=subprocess.STDOUT)
    try:
        for i in range(180):
            if proc.poll() is not None: raise RuntimeError('model service stopped')
            try:
                with http.open(url+'/health',timeout=1) as resp:
                    if json.load(resp).get('status')=='ok': break
            except OSError: pass
            time.sleep(.5)
        else: raise RuntimeError('model did not become ready')
        for expected in secrets.SystemRandom().sample(list(colors),2):
            data=png(colors[expected])
            task={'model':alias,'temperature':0,'max_tokens':125,'stream':False,
                  'messages':[{'role':'user','content':[{'type':'image_url','image_url':{'url':'data:image/png;base64,'+base64.b64encode(data).decode()}},{'type':'text','text':'Inspect the supplied picture. Use the record_color tool to report the dominant color.'}]}],
                  'tools':[{'type':'function','function':{'name':'record_color','description':'Record the color visible across the picture','parameters':{'type':'object','properties':{'color':{'type':'string','enum':list(colors)}},'required':['color']}}}], 'tool_choice':'auto'}
            req=urllib.request.Request(url+'/v1/chat/completions',data=json.dumps(task).encode(),headers={'Content-Type':'application/json'})
            start=time.monotonic()
            with http.open(req,timeout=240) as resp: result=json.load(resp)
            first=result['choices'][0]
            calls=first['message'].get('tool_calls') or []
            arg=calls[0]['function'] if len(calls)==1 else {}
            try: returned=json.loads(arg.get('arguments','{}')).get('color')
            except ValueError: returned=None
            rows.append({'inputPngSha256':hashlib.sha256(data).hexdigest(),'expected':expected,'selectedTool':arg.get('name'),'returned':returned,'elapsedSeconds':round(time.monotonic()-start,2),'usage':result.get('usage'),'passed':arg.get('name')=='record_color' and returned==expected})
            print(json.dumps(rows[-1]),flush=True)
    finally:
        proc.terminate()
        try: proc.wait(timeout=12)
        except subprocess.TimeoutExpired: proc.kill();proc.wait()
out={'schema':'sobol.local-model.visual-tool-preflight/v1','engine':'ggml-org/llama.cpp@bf062c60187c94a50aa292ed79fda3e1f0e03ab1','hfRevision':'52d6c8ffea26cc873ac5ad116f8631268d7eb503','model':alias,'rawLocalRequests':len(rows),'providerCharge':0,'rows':rows,'result':'pass' if len(rows)==2 and all(x['passed'] for x in rows) else 'failed'}
(args.output/'visual-receipt.json').write_text(json.dumps(out,indent=2)+'\n')
sys.exit(0 if out['result']=='pass' else 1)
