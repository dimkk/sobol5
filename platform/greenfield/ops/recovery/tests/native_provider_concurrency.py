"""Assert real simultaneous loopback requests retain their native model and distinct identities."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import threading
import urllib.request

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from native_inference import deterministic_provider


def verify():
    gate=threading.Barrier(2)
    def reply(request,ordinal):
        gate.wait(timeout=8)
        return request["model"]+":"+str(ordinal)
    with deterministic_provider("parallel-receiver",alternate_model="inert-alt",reply_to_request=reply) as w:
        first,second=w.selection.split("/")[1],w.alternate_selection.split("/")[1]
        configured=next(iter(w.config["providers"].values()))
        assert set(configured["models"])=={first,second}
        def send(model):
            body=json.dumps({"model":model,"messages":[{"role":"user","content":w.prompt}]}).encode()
            call=urllib.request.Request(configured["settings"]["baseURL"]+"/chat/completions",data=body,
                                        headers={"content-type":"application/json"})
            with urllib.request.urlopen(call,timeout=12) as response:
                frames=[json.loads(s[6:]) for s in response.read().decode().splitlines() if s.startswith("data: {")]
            assert all(item["model"]==model for item in frames)
            content=next(v["choices"][0]["delta"]["content"] for v in frames if "content" in v["choices"][0]["delta"])
            identity,ordinal=content.split(":")
            assert identity==model and all(v["id"]=="chatcmpl-witness-"+ordinal for v in frames)
            return int(ordinal)
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(send,(first,second)))==[1,2]
        assert len(set(w.request_digests))==2


if __name__=="__main__":
    verify()
