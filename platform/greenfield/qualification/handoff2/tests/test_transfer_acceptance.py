"""Cross-host verification must preserve both halves of a native acceptance."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from handoff_host import native_acceptance_origin


class TransferAcceptance(unittest.TestCase):
    def test_exact_native_and_office_pair(self):
        proof = dict(id="event", digest="sha256:"+"a"*64)
        cmd = dict(key="signed", order="work", receiptOid="c"*40, criteria="criteria", result="result")
        review = dict(nativeCommand=cmd, acceptanceRef={"id":"s5.ns.bWFya2Vy"}, proofRef=proof)
        evidence = {"kind":"evidence","oid":cmd["receiptOid"]}
        binding = dict(format="sobol.org.acceptance.v1", mode="verified",
                       verifiedReceipt="a"*64, managed={"eventId":"event"})
        signed = dict(key="signed", kind="acceptance", state="verified-accepted", origin="native-origin",
                      parent="work", text=json.dumps(binding), refs=[evidence],
                      links=[dict(rel=k, to=k) for k in ("result", "criteria")])
        marker = dict(key="marker", kind="decision", state="accepted", origin="marker-origin",
                      parent="work", text=json.dumps({"officeV1":{"review":proof}}),
                      refs=[evidence], links=[dict(rel="native-review", to=cmd["key"])])
        self.assertEqual(native_acceptance_origin([marker, signed],review), "native-origin")
        for pair in ([marker], [signed], [marker,signed,signed], [signed,{**marker,"state":"rejected"}],
                     [marker,{**signed,"kind":"decision"}], [marker,{**signed,"refs":[]}],
                     [signed,{**marker,"text":"{}"}], [signed,{**marker,"refs":[]}],
                     [signed,{**marker,"links":[dict(rel="native-review",to="signed",external="foreign")]}],
                     [marker,{**signed,"text":json.dumps({**binding,"verifiedReceipt":"b"*64})}]):
            with self.subTest(pair=pair), self.assertRaises(AssertionError):
                native_acceptance_origin(deepcopy(pair),review)
