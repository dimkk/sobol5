import json,subprocess,traceback
from pathlib import Path
from types import SimpleNamespace
from installed import launch,digest
from execution_scenario import exercise
from office_mcp_scenario import request_id
from rendezvous import owner_rpc

kit=Path('/dev/shm/current374/kit')
archive=Path('/dev/shm/current374/input/sobol-engineering-linux-x64.tar.gz')
generation='423074f6713ff62f09e5df7f8ee10029275dd77f6b880b1b2728131c91b21d30'
directory=Path(__file__).resolve().parent
out=directory.parent/'evidence'/'installed-keeper.json'
args=SimpleNamespace(kit=kit,output=out,verified=[],rendezvous=None,chromium=None,playwright_root=None)
receipt={"schema":"sobol.h2.installed-keeper-diagnostic.v1","disposition":"hold","runtimeSha256":digest(archive),"generation":generation,
         "source":"374af2f992834b6cdedff03de46c6c1b6ccb611b","harness":"bfb271e00ce6cb7623e8656d550dd0e0068f0819","completed":args.verified}
try:
    if receipt["runtimeSha256"]!="1c824415f2ad1b62d534b61dd01d6c4e6066b6ce734bbe68bad64bcca8fd5431":
        raise AssertionError("runtime mismatch")
    with launch(kit,generation,True) as (origin,secret,sid,mcp,database,restart,standard,count,witness):
        def exchange(tag,payload):
            inp={"origin":origin,"bootstrap":secret,"tag":tag,"payload":payload}
            process=subprocess.run([kit/'generation/bin/node',directory/'mcp_receiver_owner.mjs'],input=json.dumps(inp),text=True,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=30)
            return json.loads(process.stdout)
        args.owner_channel=(origin,secret,exchange)
        mcp.initialize()
        args.verified.append({"phase":"native-stock-T3",**standard()})
        created=owner_rpc(args,origin,secret,"Command","organization.create",{"requestId":request_id(),"expected":{"policyRevision":1},
            "args":{"name":"Isolated keeper probe","initialState":"paused","advisorDefinitionRef":{"id":"keeper-reference","digest":"sha256:"+"2"*64}}})
        assert created["status"]=="succeeded",created.get('error')
        specs=json.loads((directory/'catalog.json').read_text())
        try:
            execution=exercise(args,origin,secret,sid,mcp,specs if isinstance(specs,list) else specs['operations'],database,args.verified[0],witness,created['resultRef']['scope'])
            receipt['execution']=execution
        finally:
            receipt['wirePostSha256']=witness.request_digests
except Exception as exc:
    import urllib.error
    if isinstance(exc,urllib.error.HTTPError):
        receipt["httpStatus"]=exc.code
        receipt["nativeError"]=json.loads(exc.read(5000)).get("error")
    receipt["path"]=[{"function":i.name,"file":Path(i.filename).name,"line":i.lineno} for i in traceback.extract_tb(exc.__traceback__)]
    frame=traceback.extract_tb(exc.__traceback__)[-1]
    receipt.update(errorType=type(exc).__name__,file=Path(frame.filename).name,line=frame.lineno)
    if isinstance(exc,(AssertionError,TimeoutError,ValueError,RuntimeError)): receipt['reason']=str(exc)[:340]
finally:
    out.write_text(json.dumps(receipt,sort_keys=True,indent=2)+"\n")
print(json.dumps({"receipt":str(out),"phases":[v["phase"] for v in args.verified],"reason":receipt.get("reason"),"error":receipt.get("errorType")}),flush=True)
