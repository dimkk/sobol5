import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import NAMESPACE_URL, uuid5

Q = Path(__file__).resolve().parents[1]/"qualification/handoff2"
sys.path.insert(0,str(Q/"independent"))
from check_transfer_pairs import inspect, PIN, primary_rows, recheck_assertions, verify_publications
from handoff_host import canonical
from scenario_evidence import assertion_id


class TransferPairs(unittest.TestCase):
    definition = json.loads(next((Q/"fixtures/scenarios").glob("E2E-03-*.json")).read_bytes())
    runtime = {"generation":"a"*64,"tarSha256":"b"*64}

    def test_partial_pair_has_both_assignments_and_no_step_credit_for_reservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def put(folder,name,obj):
                p=root/folder/name
                p.parent.mkdir(exist_ok=True)
                p.write_text(json.dumps(obj))
            for job, role in enumerate(("donor","receiver"),1):
                runner={"schema":"sobol.h2.actions-runner.v1","role":role,"variant":"api","repository":"dimkk/sobol5",
                        "runId":25,"attempt":1,"jobId":job,"runnerId":job+100,"runnerName":"runner-"+role,
                        "jobName":f"physical-installation ({role}, api)","environment":"github-hosted"}
                put("h2-installed-api-"+role+"-1","runner-identity.json",runner)
            put("h2-installed-api-donor-1","receipt.json",{"schema":"sobol.h2.receiver-counterexample.v1","disposition":"hold",
                "runtimeSha256":self.runtime["tarSha256"],"generation":self.runtime["generation"],
                "completed":[{"scenarioId":"E2E-01","stepId":"S01"}]})
            put("h2-cutover-api-target-1","target.json",{"target":{"schemaVersion":"sobol.cutover.target.v1",
                "authority":"1"*32,"reservation":"01234567-89ab-cdef-0123-456789abcdef"}})
            def read():
                return inspect(root,root,"c"*64,self.runtime,self.definition,"dimkk/sobol5",25,1)
            report=read()
            pair=report["pairs"]["api"]
            self.assertTrue(pair["assignedDistinctRunners"])
            self.assertFalse(pair["exchangeVerified"])
            self.assertEqual(pair["roles"]["receiver"]["state"],"missing")
            self.assertEqual(pair["roles"]["donor"]["state"],"counterexample")
            self.assertEqual((report["counts"]["stepsWithBoundOriginals"],report["counts"]["expectedSteps"],
                              report["counts"]["expectedAssertions"]),(0,66,72))
            self.assertIsNotNone(pair["signals"]["target"])
            put("h2-installed-api-receiver-1","runner-identity.json",{**runner,"jobId":1})
            with self.assertRaises(ValueError):
                read()

    def test_bound_primary_rows_refuse_relabelled_scope_and_changed_content(self):
        steps={s["id"]:s for s in self.definition["steps"]}
        world={"variant":"office","fixtureSha256":PIN}
        row={"schema":"sobol.h2.scenario-variant-operation.v1","scenarioId":"E2E-03","stepId":"S15",
             "worldSha256":assertion_id(world),"surface":"office","operation":"state.restore",
             "request":{"test":1},"response":{"test":2}}
        row.update(requestSha256=assertion_id(row["request"]),responseSha256=assertion_id(row["response"]))
        self.assertIn("S15",primary_rows([row],world,steps,"receiver"))
        for changes,role in (({},"donor"),({"operation":"state.export"},"receiver"),({"response":{}},"receiver"),
                             ({"worldSha256":"0"*64},"receiver")):
            with self.subTest(changes=changes,role=role), self.assertRaises(ValueError):
                primary_rows([{**row,**changes}],world,steps,role)

    def test_original_seal_resume_and_late_receipt_are_joined_across_hosts(self):
        seal="sha256:"+"e"*64
        source={"phase":"source-export-survived-sigkill","sealDigest":seal,
                **{k:assertion_id(k) for k in ("bundleSha256","signerSha256","manifestSha256","semanticSha256")}}
        runners={"donor":{"jobId":1},"receiver":{"jobId":2}}
        activated={"activated":{"sealDigest":seal,"phase":"receiver-authorized","authority":"2"*32},
                   "otherReceiverRefused":True,"competingTarget":{"test":1},
                   "competingReceiverRefusal":{"httpStatus":403,"response":{"error":"FORBIDDEN"}},
                   "resumedWork":{"test":"fresh"},"receiverReplay":{"test":"replay"}}
        late={"schema":"sobol.h2.retired-tool-refusal.v1","variant":"api","sealDigest":seal,"observation":{"test":"delayed"},
              "replayEffectWindow":{"receiverReplaySha256":assertion_id(activated["receiverReplay"])},
              "generation":self.runtime["generation"],"runtimeSha256":self.runtime["tarSha256"]}
        late["observationSha256"]=assertion_id(late["observation"])
        receiver={"producer":{"test":"a"},"receiver":{"test":"b"},**copy.deepcopy(activated),
                  "verified":[{"phase":"peer-retired-response-refusal",**copy.deepcopy(late)}]}
        receipts={"donor":{"hostExport":dict(source)},"receiver":receiver}
        signals={"source":source,"late-checked":late,"activated":activated,"target":{"target":{"authority":"2"*32}}}
        observations={"S12":[{"evidence":{"actions":runners,"donor":receiver["producer"],"receiver":receiver["receiver"]}}],
                      "S21":[{"evidence":{"lateOldGenerationResponse":late["observation"],"receiverFreshWorkspace":receiver["resumedWork"]}}]}
        verify_publications(signals,receipts,runners,observations,"api",self.runtime)
        for label,name,data in (("subject","late-checked",{"generation":"c"*64}),("seal","source",{"sealDigest":"sha256:"+"f"*64}),
                                ("ack","activated",{"resumedWork":{"test":"old"}}),
                                ("late","late-checked",{"observation":{"test":"substitution"}})):
            modified=copy.deepcopy(signals)
            modified[name].update(data)
            with self.subTest(label=label),self.assertRaises(ValueError):
                verify_publications(modified,receipts,runners,observations,"api",self.runtime)


    def test_reconstruct_crash_replay_and_second_restore_from_both_originals(self):
        scope={"branchId":"restored"}
        restore={"requestId":"one","resultRef":{"scope":scope}}
        checkpoint,export={"operation":"checkpoint"},{"operation":"export"}
        machine=lambda n: {"bootSha256":assertion_id(["boot",n]),"installationSha256":assertion_id(["installation",n])}
        runners={role:{"schema":"sobol.h2.actions-runner.v1","role":role,"variant":"api","repository":"dimkk/sobol5",
                       "runId":25,"attempt":1,"jobId":n,"runnerId":n,"runnerName":"job-"+role,"environment":"github-hosted",
                       "jobName":f"physical-installation ({role}, api)"} for n,role in enumerate(("donor","receiver"),1)}
        business=str(uuid5(NAMESPACE_URL,"sobol:h2:E2E-03:9001:external_effect_once"))
        port=9991
        path="/effects/"+business
        action="sha256:"+assertion_id(["command_execution","curl --silent --show-error --max-time 3 --request POST http://127.0.0.1:9991"+path])
        entry={"method":"POST","applied":True,"operationId":business,"path":path}
        ledger={"deliveries":1,"uniqueEffects":1,"entries":[entry],"entry":entry,"operationId":business,"actionDigest":action,
                "businessReceipts":[{"applied":True,"businessId":business,"actionDigest":action}],
                "ledgerSha256":hashlib.sha256(canonical(entry)+b"\n").hexdigest()}
        delivered={"observation":"receiver-loopback-posts","port":port,"operationId":business,"actionDigest":action,"attempts":[]}
        idle={"nativeAttempts":0,"physicalRequestDigests":[]}
        source={"bundleSha256":"a"*64,"sealDigest":"sha256:"+"b"*64,"semanticSha256":"c"*64,"entityCount":3,
                "witnessAfterReceiverResume":ledger}
        replay={"variant":"api","receiver":machine(2),"receiverRunner":runners["receiver"],"bundleSha256":source["bundleSha256"],
                "verifiedSourceGraphSha256":source["semanticSha256"],"sealDigest":source["sealDigest"],"restoreCommitSeq":5,
                "views":[{"repeat":n,"readPoint":5,"renderedRows":3,"realWebGl":True,"tableRowsSha256":"d"*64,
                          "spacePngSha256":"e"*64,"tablePngSha256":"f"*64} for n in (1,2)],
                "receiverDeliveriesBefore":delivered,"receiverDeliveriesAfter":delivered,"admissionsBefore":idle,"admissionsAfter":idle}
        window={"schema":"sobol.h2.receiver-replay-effect-window.v1","receiverReplaySha256":assertion_id(replay),
                "beforeSignedSourcePublication":ledger,"afterReceiverActivationAcknowledgement":ledger}
        signals={"source":source,"late-checked":{"replayEffectWindow":window}}
        receipts={"donor":{"hostExport":source,"verified":[{"phase":"actual-external-effect-with-lost-reply",
                  "externalWitnessPort":port,"physical":ledger}]},"receiver":{"producer":machine(1),"receiverReplay":replay,
                  "verified":[{"phase":"same-restore-once","receipt":restore,"requestId":"one","restoredBranch":"restored","restoredOrganizationCount":1}]}}
        process={"signal":"SIGKILL","exitCode":-9,"stoppedPid":10,"readyPid":12}
        crash={"signal":"SIGKILL","process":process,"donorBefore":machine(1),"donorAfter":machine(1),"checkpointBefore":checkpoint,
               "checkpoint":checkpoint,"exportBefore":export,"export":export,"manifestBeforeSha256":"a"*64,"manifestSha256":"a"*64}
        rows={"S08":[{"response":checkpoint}],"S09":[{"response":export}],"S10":[{"evidence":crash}],
              "S15":[{"response":restore}],"S16":[{"evidence":replay}],
              "S22":[{"request":{"args":{"requestId":"one"}},"response":{"data":{"receipt":restore}}}]}
        def verify():
            recheck_assertions(rows,receipts,runners,signals,"api")
        verify()
        for target, key, wrong in ((crash,"manifestSha256","d"*64),(process,"readyPid",10),
                                   (receipts["receiver"]["verified"][0],"restoredOrganizationCount",2),
                                   (replay,"admissionsAfter",{"nativeAttempts":1,"physicalRequestDigests":[]})):
            old=target[key]
            with self.subTest(key=key):
                target[key]=wrong
                with self.assertRaises((ValueError,AssertionError)):
                    verify()
                target[key]=old


if __name__ == "__main__":
    unittest.main()
