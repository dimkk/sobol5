"""Tests the verifier's model handshake and evidence correlation without claiming an installed run."""
import json
import threading
import unittest
from types import SimpleNamespace

from advisor_scenario import NativeOfficeActor


class AdvisorFixtureTest(unittest.TestCase):
    def test_correlates_real_offered_tool_args_and_ignores_a_deliberately_discarded_result(self):
        witness = SimpleNamespace(response="completed",request_digests=["d1","d2","d3"])
        actor = NativeOfficeActor(witness)
        scope = {"branchId":"b","organizationId":"o","extent":"subtree","rootId":"order"}
        payload = {"scope":scope,"expected":{"branchRevision":2},"requestId":"r","args":{"name":"experiment"}}
        result = {"requestId":"r","operationId":"op","status":"succeeded","intentDigest":"d","audit":{"channel":"mcp"}}
        offered = {"tools":[{"type":"function","function":{"name":"native_sobol_branch_fork"}}],"messages":[]}
        def engine():
            request = offered
            for ordinal in (1,2,3):
                chosen = actor.answer(request, ordinal)
                if ordinal == 3:
                    self.assertEqual(chosen, witness.response)
                    return
                self.assertEqual(chosen, {"name":"native_sobol_branch_fork","arguments":payload})
                cid = "invocation-" + str(ordinal)
                request = {**offered, "messages":[{"role":"assistant","tool_calls":[{"id":cid,"function":{
                               "name":chosen["name"],"arguments":json.dumps(chosen["arguments"])}}]},
                               {"role":"tool","tool_call_id":cid,"content":json.dumps(result)}]}
        thread = threading.Thread(target=engine,daemon=True)
        thread.start()
        self.assertTrue(actor.ready.wait(2))
        self.assertIsNone(actor.call("branch.fork",payload,discard_result=True,timeout=2))
        self.assertEqual(actor.call("branch.fork",payload,timeout=2),result)
        actor.queue.put(None)
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertIsNone(actor.failure)
        self.assertEqual([c["toolCallId"] for c in actor.calls],["invocation-1","invocation-2"])
        self.assertEqual([c["discardedAtModel"] for c in actor.calls],[True,False])
        self.assertNotIn("resultSha256",actor.calls[0])
        self.assertEqual(len(actor.calls[1]["resultSha256"]),64)
        with self.assertRaises(ValueError):
            actor.call("unregistered.tool",payload)


if __name__ == "__main__":
    unittest.main()
