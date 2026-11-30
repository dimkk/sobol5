import concurrent.futures
import hashlib
import http.client
import json
from pathlib import Path
import socket
import sys
import unittest
from urllib.parse import urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from native_inference import deferred_providers, deterministic_provider


def submit(port, model, prompt):
    raw = json.dumps({"model":model,"messages":[{"role":"user","content":prompt}]}).encode()
    request = http.client.HTTPConnection("127.0.0.1",port,timeout=3)
    try:
        request.request("POST","/v1/chat/completions",raw,{"content-type":"application/json"})
        response = request.getresponse()
        return response.status,response.read(),hashlib.sha256(raw).hexdigest()
    finally:
        request.close()


class DeferredProviders(unittest.TestCase):
    def test_two_real_ports_activate_once_with_one_routed_observation(self):
        seen = []
        def reply(request,ordinal):
            seen.append((request["model"],ordinal))
            return "answer-" + str(ordinal)
        with deferred_providers("dual-seed",reply) as (config,count,w,start):
            ports=[urlsplit(provider["settings"]["baseURL"]).port for provider in config["providers"].values()]
            self.assertEqual(len(set(ports)),2)
            for port in ports:
                with self.assertRaises(ConnectionRefusedError):
                    socket.create_connection(("127.0.0.1",port),timeout=1)
            self.assertEqual(count(),0)
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                first,second=list(pool.map(lambda _:start(),range(2)))
            self.assertEqual(first,second)
            self.assertEqual([d["port"] for d in first],ports)
            for i,d in enumerate(first,1):
                self.assertEqual(d["providerId"]+"/"+d["model"],[w.selection,w.alternate_selection][i-1])
                status,body,sha=submit(d["port"],d["model"],w.prompt)
                self.assertEqual(status,200)
                self.assertIn(("answer-"+str(i)).encode(),body)
                self.assertEqual(w.request_digests[-1],sha)
                self.assertEqual(w.received[-1],{"providerId":d["providerId"],"port":d["port"],"ordinal":i,"acceptedOrdinal":i,"sha256":sha})
            self.assertEqual(submit(ports[0],first[1]["model"],w.prompt)[0],422)
            self.assertNotIn("acceptedOrdinal",w.received[-1])
            self.assertEqual(count(),3)
            self.assertEqual(len(w.request_digests),2)
            self.assertEqual(seen,[(d["model"],i) for i,d in enumerate(first,1)])
        for port in ports:
            with self.assertRaises(ConnectionRefusedError):
                socket.create_connection(("127.0.0.1",port),timeout=1)
        with self.assertRaises(RuntimeError):
            start()

    def test_unactivated_context_and_existing_single_receiver(self):
        with deferred_providers("no-start") as (config,count,w,start):
            self.assertEqual(count(),0)
        with self.assertRaises(RuntimeError):
            start()
        with deterministic_provider("legacy",alternate_model="alternate") as w:
            provider,model=w.alternate_selection.split("/")
            url=w.config["providers"][provider]["settings"]["baseURL"]
            status,answer,_=submit(urlsplit(url).port,model,w.prompt)
            self.assertEqual(status,200)
            self.assertIn(w.response.encode(),answer)
            self.assertEqual(len(w.request_digests),1)


if __name__=="__main__":
    unittest.main()
