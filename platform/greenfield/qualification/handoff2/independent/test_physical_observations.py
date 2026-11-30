"""Calibrate the detached transcript reader against the receiver. No release receipts are issued here."""
import contextlib
from copy import deepcopy
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import unittest
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/"ops/recovery"))
import native_admission_smoke as smoke
from physical_observations import CASES,change_retry,trace


class PhysicalReaderCalibration(unittest.TestCase):
    def test_real_receiver_responses_and_individual_digest_tampering(self):
        with contextlib.ExitStack() as stack:
            downstream = stack.enter_context(smoke.native_inference.deterministic_provider("reader-calibration"))
            server = ThreadingHTTPServer(("127.0.0.1",0),smoke.Receiver)
            stack.callback(server.server_close)
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
            provider_id,model = downstream.selection.split("/",1)
            server.downstream = downstream.config["providers"][provider_id]["settings"]["baseURL"]
            server.observe = lambda: None
            origin = "http://127.0.0.1:" + str(server.server_port)
            for name in CASES:
                with self.subTest(case=name):
                    root = "root-"+name
                    session = "child" if name=="subagent" else root
                    server.case = {"name":name,"workOrderId":"work-"+name,"bearer":"calibration-marker","rootSession":root,
                                   "session":session,"waitCompleted":True,"events":[],"posts":[]}
                    def request(path, raw, auth=False):
                        headers = {"Content-Type":"application/json"}
                        if auth:
                            headers["Authorization"] = "Bearer "+server.case["bearer"]
                        req = urllib.request.Request(origin+path,data=raw,headers=headers)
                        try:
                            with urllib.request.urlopen(req,timeout=3) as response:
                                response.read()
                                return response.status
                        except urllib.error.HTTPError as error:
                            error.read()
                            return error.code
                    for i in range(2 if name in ("retry","two-steps","second-denied") else 1):
                        if name in ("tampered","missing"):
                            continue
                        content = downstream.prompt + ("" if name=="retry" else str(i))
                        wire = json.dumps({"model":model,"messages":[{"role":"user","content":content}]}).encode()
                        identity = {"attemptID":"physical-"+str(i),"logicalID":"logical-"+str(i),
                                    "turnAttempt":"attempt-"+name,"rootSession":root,"sessionID":session,"model":downstream.selection,
                                    "endpoint":origin+"/v1/chat/completions","requestKind":"primary","bodyDigest":hashlib.sha256(wire).hexdigest(),
                                    "maxInputTokens":256,"maxOutputTokens":64,"maxWallMs":10000}
                        def control(kind, **extra):
                            raw = json.dumps({**identity,**extra,"kind":"office.model."+kind}).encode()
                            return request("/api/sobol/v1/admit",raw,True)
                        if name!="ordinary":
                            status = control("reserve")
                            if status!=200 or not server.case["events"][-1]["response"]["matchesExpected"]:
                                continue
                        if request("/v1/chat/completions",wire)==200 and name!="ordinary":
                            control("settle",inputTokens=17,outputTokens=5)
                            if name=="settle-failed":
                                control("settle",inputTokens=17,outputTokens=5)
                    case = smoke.public_case(server.case)
                    self.assertEqual(trace(case,[17,5])["physicalPosts"],len(server.case["posts"]))
                    if name=="retry":
                        for field,value in (("turnAttempt","another"),("bodyDigest","0"*64),("attemptID",case["reserves"][0])):
                            damaged = deepcopy(case)
                            change_retry(damaged,field,value)
                            with self.assertRaises(ValueError):
                                trace(damaged,[17,5])
                    for event in case["events"]:
                        if event["action"] in ("reserve","settle"):
                            outcome = event["response"]
                            original = outcome["bodySha256"]
                            outcome["bodySha256"] = "f"*64
                            with self.assertRaisesRegex(ValueError,"ACK shape/digest"):
                                trace(case,[17,5])
                            outcome["bodySha256"] = original


if __name__ == "__main__":
    unittest.main()
