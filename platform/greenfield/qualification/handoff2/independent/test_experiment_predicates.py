"""Regression controls for the E2E-02 independent observations using explicit test data."""
import copy
import hashlib
import json
import unittest
from pathlib import Path
import sys

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]

from experiment_predicates import digest, fork_checks, pause_checks, transfer_checks, rendered
from review_experiment_parity import witnessed_failure


def scope(branch):
    return {"branchId":branch, "organizationId":"org", "rootId":None, "extent":"subtree"}


def point(branch, seq):
    return {"branchId":branch, "mode":"at", "commitSeq":seq}


def projection(branch, seq, items, edges=None):
    rows = [{"id":k,"originId":o,"parentId":p} for k,o,p in items]
    result = {"scope":scope(branch),"readPoint":point(branch,seq),"entities":rows,"entitySha256":digest(rows)}
    if edges is not None:
        result.update(dependencies=edges,dependencySha256=digest(edges))
    return result


class ExperimentPredicates(unittest.TestCase):
    def test_internal_links_and_source_projection(self):
        def edge(a,b):
            return {"id":"edge","fromId":a,"toId":b,"relation":"depends_on","external":False,"state":"unknown"}
        before = projection("main",4,[("a","root",None),("b","work","a")],[edge("a","b")])
        child = projection("child",1,[("x","root",None),("y","work","x")],[edge("x","y")])
        receipt = {"resultRef":{"scope":scope("child")}}
        row = {"receipt":receipt,"originRemap":[{"originId":"root","sourceId":"a","childId":"x"},{"originId":"work","sourceId":"b","childId":"y"}],
               "authorityCounts":dict.fromkeys(("grants","activeWorkers","fundingAuthorizations","modelCharges"),0),
               "inheritedFundingGroups":0,"sourceObserverDenied":True,
               "projections":{"checkpoint":before,"sourceBefore":before,"sourceAfter":copy.deepcopy(before),"child":child}}
        checkpoint = {"request":{"scope":scope("main"),"args":{"fromReadPoint":point("main",4)}},
                      "response":{"resultRef":{"digest":"checkpoint"}}}
        recovered = {"queried":receipt,"retried":receipt,"request":{"args":{"checkpointRef":{"digest":"checkpoint"}}}}
        self.assertEqual(fork_checks(row,checkpoint,recovered),[True]*3)
        row["projections"]["sourceAfter"]["entities"][0]["originId"] = "alien"
        after = row["projections"]["sourceAfter"]
        after["entitySha256"] = digest(after["entities"])
        child["dependencies"][0]["toId"] = "x"
        child["dependencySha256"] = digest(child["dependencies"])
        row["authorityCounts"]["grants"] = 1
        self.assertEqual(fork_checks(row,checkpoint,recovered),[False]*3)

    def test_original_dom_bytes_and_independent_pause(self):
        op = {"response":{"commitSeq":9}, "request":{"scope":scope("child")}}
        req = {"scope":scope("child"),"readPoint":point("child",9),"args":{},"page":{"limit":50,"cursor":None}}
        data = {"items":[{"id":"child","organizationId":"org","activationGeneration":2,"executionState":"paused"}]}
        reply = {"data":data,"readPoint":point("child",9),"page":{"returned":1,"hasMore":False,"nextCursor":None}}
        visible = json.dumps(rendered(data),ensure_ascii=False)
        physical = {"wireExchange":{"request":{"id":"3","tag":"sobol.officeQuery","operation":"branches.list","input":req},
                                "response":{"requestId":"3","exitTag":"Success"}}, "visibleProjectionJson":visible,
                    "visibleResultSha256":hashlib.sha256(visible.encode()).hexdigest(),"visibleQueryResult":True}
        physical.update(staged=False,confirmed=False,visibleReceipt=False)
        exchange = {"method":"tools/call","name":"sobol_branches_list","protocol":"2025-06-18","requestId":3,"responseId":3,
                    "argumentsSha256":digest(req),"structuredResultSha256":digest(reply)}
        admissions = {"admittedWorkers":[["a","b","c"]],"physicalAttempts":[["a","c","d"]]}
        row = {"pauseReceipt":op["response"],"before":admissions,"after":copy.deepcopy(admissions),"physicalBefore":["r"],
               "physicalAfter":["r"],"pauseReads":{"request":req,"office":reply,"mcp":copy.deepcopy(reply),"physical":physical,"mcpExchange":exchange}}
        self.assertEqual(pause_checks(row,op),[True,True])
        row["after"]["physicalAttempts"].append(["z"])
        row["pauseReads"]["mcp"]["data"]["items"][0]["executionState"]="running"
        exchange["structuredResultSha256"] = digest(row["pauseReads"]["mcp"])
        self.assertEqual(pause_checks(row,op),[False,False])
        physical["wireExchange"]["response"]["requestId"]="other"
        with self.assertRaises(ValueError): pause_checks(row,op)

    def test_selected_transfer_and_independent_unrelated_state(self):
        main, child = scope("main"),scope("child")
        right = {"receipt":{"resultRef":{"id":"decision","digest":"v"},"commitSeq":5},
                 "artifactRef":{"id":"a","digest":"h"},"criteriaRef":{"id":"crit","digest":"c"},"producer":{"workOrderId":"order"}}
        receipt = {"commitSeq":9,"resultRef":{"id":"added","digest":"h"}}
        op = {"request":{"scope":main,"args":{"source":{"scope":child,"readPoint":point("child",5)},"artifactRef":right["artifactRef"],
                    "acceptanceRef":right["receipt"]["resultRef"],"criteriaRef":right["criteriaRef"]}},"response":receipt}
        left = {"source":"main"}
        before = projection("child",5,[("a","result",None)])
        p = {"sourceBefore":before,"sourceAfter":copy.deepcopy(before),"targetBefore":projection("main",8,[("m","root",None)]),
             "targetAfter":projection("main",9,[("m","root",None),("added","result","m")])}
        awards = {"left":left,"right":right}
        result = {**awards, "ownerTransfer":receipt,"transferredArtifact":{"digest":"h","producerWorkOrderId":"order","acceptanceIds":[]},
                  "transferProjections":p}
        self.assertEqual(transfer_checks(result,op,awards),[True,True])
        result["transferredArtifact"]["acceptanceIds"]=["wrong"]
        p["targetAfter"] = projection("main",9,[("m","changed",None),("added","result","m")])
        self.assertEqual(transfer_checks(result,op,awards),[False,False])

    def test_missing_post_is_not_evidence_a_success_was_delivered(self):
        row = {"scenarioId":"E2E-02","stepId":"S07","phase":"fork-response-already-delivered-to-model","modelToolCall":{}}
        self.assertEqual(witnessed_failure({},[row],{}),[])


if __name__ == "__main__":
    unittest.main()
