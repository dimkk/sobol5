import json,subprocess,traceback
from pathlib import Path
from types import SimpleNamespace
from installed import launch,digest
from execution_scenario import exercise
from office_mcp_scenario import request_id
from rendezvous import owner_rpc

kit=Path('/dev/shm/current10a3/kit')
archive=Path('/dev/shm/current10a3/input/sobol-engineering-linux-x64.tar.gz')
generation='9eb3ce1cdbed4725cbde268484427e62b0e320f823360169cb0d08aa4eda95b5'
directory=Path(__file__).resolve().parent
out=directory.parent/'evidence'/'installed-keeper.json'
args=SimpleNamespace(kit=kit,output=out,verified=[],rendezvous=None,chromium=None,playwright_root=None)
receipt={"schema":"sobol.h2.installed-keeper-diagnostic.v1","disposition":"hold","runtimeSha256":digest(archive),"generation":generation,
         "source":"10a3b9b3f0e401ea8000680b245389da206618ef","harness":"1090e669e0213eed312426560caa69021a3ff348","completed":args.verified}
try:
    if receipt["runtimeSha256"]!="59f7729ca8b8d253837a217fcc601dbba001f1181939d9d6ee886310740c8015":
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
