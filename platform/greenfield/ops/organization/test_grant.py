import json
from pathlib import Path
import tempfile
import unittest

from grant import identity,issue

class GrantTest(unittest.TestCase):
    def test_repeat_preserves_secret_and_budget_and_refuses_reassignment(self):
        with tempfile.TemporaryDirectory() as temp:
            store=Path(temp)
            intent=dict(providerInstanceId="fresh",generation=1,workOrderId="s5."+"w"*22+".d29yaw",allowedCommands=[],
                        threadId="thread",commandId="issue-1",workerId="a"*64,criteriaDigest="b"*64,artifactDigest="c"*64,
                        maxModelAttempts=2,fixtureUrl="http://127.0.0.1:4242/v1/chat/completions")
            response=issue(store,"inert",intent)
            data=store/(identity("fresh")+".json")
            original=data.read_bytes()
            self.assertEqual(issue(store,"inert",intent),response)
            self.assertEqual(original,data.read_bytes())
            self.assertNotIn(json.loads(original)["workerToken"],json.dumps(response))
            with self.assertRaises(ValueError): issue(store,"inert",{**intent,"maxModelAttempts":3})
            with self.assertRaises(ValueError): issue(store,"inert",{**intent,"credentialDigest":"a"*64})
            with self.assertRaises(ValueError): issue(store,"inert",intent,{"workerId":"wrong"})
