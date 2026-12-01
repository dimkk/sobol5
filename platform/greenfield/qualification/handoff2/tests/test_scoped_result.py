"""Public artifact membership and resolution must agree at the same authorized cut."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from execution_scenario import scoped_result


class ArtifactPages(unittest.TestCase):
    def setUp(self):
        self.scope = {"organizationId":"org","branchId":"branch","rootId":"root","extent":"subtree"}
        self.cut = {"branchId":"branch","commitSeq":37,"branchRevision":15}
        self.ref = {"id":"object","digest":"sha256:"+"a"*64}
        self.actual = {**self.ref,"producerWorkOrderId":"producer","availability":"available"}
        self.sequence = []
        self.proof = {"pages":[]}
        self.pages = {
            None: ([{"id":"other","kind":"artifact"}], "second"),
            "second": ([{"id":"object","kind":"artifact"}], "third"),
            "third": ([{"id":"last","kind":"order"}], None),
        }

    def run_read(self, alter=None):
        def read(op, scope, point=None, arguments=None, page=None):
            self.assertEqual(scope,self.scope)
            self.sequence.append((op,deepcopy(point),deepcopy(page)))
            if point is None:
                self.assertEqual((op,page),("organization.get",{"limit":1}))
                return {"readPoint":self.cut}
            self.assertEqual(point,{"mode":"at","branchId":"branch","commitSeq":37})
            if op=="artifact.get":
                self.assertEqual(arguments,{"artifactRef":self.ref})
                reply = {"readPoint":dict(self.cut),"data":{"artifact":dict(self.actual)}}
            else:
                self.assertEqual((op,page["limit"]),("organization.get",50))
                items,nxt = self.pages[page.get("cursor")]
                reply = {"readPoint":dict(self.cut),"data":{"organizationId":"org","entities":deepcopy(items)},
                         "page":{"returned":len(items),"nextCursor":nxt,"hasMore":nxt is not None}}
            if alter: alter(op,page,reply)
            return reply
        return scoped_result(read,self.scope,"producer",self.ref,self.proof)

    def test_consumes_last_page_and_then_resolves_exact_published_object(self):
        self.run_read()
        self.assertEqual([x.get("cursor") if x else None for _,_,x in self.sequence],[None,None,"second","third",None])
        self.assertEqual([p["targetMatches"] for p in self.proof["pages"]],[0,1,0])
        self.assertEqual(self.proof["pages"][1]["nextCursorSha256"],self.proof["pages"][2]["cursorSha256"])
        self.assertEqual(self.proof["actual"],self.actual)

    def test_missing_and_repeated_or_mistyped_member(self):
        for mode in ("missing","duplicate","wrongKind"):
            with self.subTest(mode=mode):
                self.setUp()
                if mode=="missing": self.pages["second"][0][0]["id"]="absent"
                if mode=="duplicate": self.pages["third"][0][0]={"id":"object","kind":"artifact"}
                if mode=="wrongKind": self.pages["second"][0][0]["kind"]="order"
                with self.assertRaises(AssertionError): self.run_read()
                self.assertNotIn("artifact.get",[r[0] for r in self.sequence])
                self.assertEqual(self.sequence[-1][2]["cursor"],"third")

    def test_rejects_foreign_cut_or_scope_stuck_cursor_and_wrong_artifact(self):
        for field in ("commitSeq","branchRevision","branchId","organizationId","cursor","digest","id","producerWorkOrderId","availability","resolutionCut","booleanCount","overLimit","revoked"):
            with self.subTest(field=field):
                self.setUp()
                def alter(op,page,reply):
                    if op=="organization.get" and page.get("cursor")=="second":
                        if field in self.cut: reply["readPoint"][field]="foreign"
                        if field=="organizationId": reply["data"][field]="foreign"
                        if field=="cursor": reply["page"]["nextCursor"]="second"
                        if field=="booleanCount": reply["page"]["returned"]=True
                        if field=="overLimit":
                            reply["data"]["entities"] += [{"id":f"extra-{i}","kind":"order"} for i in range(50)]
                            reply["page"]["returned"]=len(reply["data"]["entities"])
                        if field=="revoked": raise PermissionError("grant revoked between pages")
                    if op=="artifact.get":
                        if field in self.actual: reply["data"]["artifact"][field]="foreign"
                        if field=="resolutionCut": reply["readPoint"]["commitSeq"]+=1
                with self.assertRaises((AssertionError, PermissionError)): self.run_read(alter)
