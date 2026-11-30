import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import home
import home_launch
import portable
from grant import issue

HERE = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(HERE / "native-smoke"))
import org_home


@unittest.skipUnless(os.environ.get("SOBOL_TEST_HOME_RUNTIME") == "1", "requires T3 with its locked runtime dependencies")
class NativeHomeDelivery(unittest.TestCase):
    checkpoint_root = "keeper"
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git = self.root/"source.git"
        subprocess.run(["git","init","--bare","-q",self.git],check=True)
        self.case=org_home.HomeCase(self.root,self.git)
        self.t3=Path(os.environ["SOBOL_TEST_T3"])
        self.node=os.environ.get("SOBOL_TEST_NODE","node")
        self.db=self.root/"source.sqlite"
        def create(op,**cmd):
            return self.command({"op":op,**cmd})
        create("init",branch="base")
        ordered=[{"kind":"matryoshka","key":"keeper","model":"inert-alt","refs":[{"kind":"home","oid":self.case.home}]},
                 {"kind":"order","key":"work","parent":"keeper","text":"NEVER RAW","refs":[]},
                 {"kind":"obligation","key":org_home.DUTY,"parent":"work","state":"open","text":org_home.RAW},
                 {"kind":"order","key":"sibling","parent":"keeper"},
                 {"kind":"obligation","key":"private-sibling-duty","parent":"sibling"}]
        for n,entity in enumerate(ordered):
            create("put",branch="base",expected=n,request="seed-"+str(n),entity=entity)
        cp=create("checkpoint",branch="base",request="cut",root=self.checkpoint_root)
        snap=create("export",checkpoint=cp["checkpoint"])
        snapshot=self.root/"point.json"
        snapshot.write_bytes(portable.canonical(snap))
        bundle=self.root/"bundle"
        anchor=portable.pack(snapshot,self.git,bundle)
        receiver=self.root/"receiving.git"
        subprocess.run(["git","init","--bare","-q",receiver],check=True)
        restored=self.root/"restored.json"
        portable.unpack(bundle,anchor["bundleSha256"],receiver,restored)
        shutil.rmtree(self.git)
        self.db.unlink()
        self.git=receiver
        self.db=self.root/"receiving.sqlite"
        create("restore",branch="child",request="restore",snapshot=json.loads(restored.read_text()))
        self.view=create("view",branch="child")
        self.order=next(e for e in self.view["entities"] if e["key"]=="work")["id"]
        self.provider="child-provider"
        self.capsule=home_launch.prepare(self.view,self.order,self.provider,1,"inert-alt",self.git,self.case.policy,["ledger"])
        self.grants=self.root/"grants"
        intent={"workOrderId":self.order,"providerInstanceId":self.provider,"generation":1,"commandId":"first",
                "threadId":"thread","workerId":"a"*64,"criteriaDigest":"b"*64,"artifactDigest":"c"*64,
                "maxModelAttempts":2,"allowedCommands":[],"fixtureUrl":"http://127.0.0.1:57681/v1/chat/completions"}
        issue(self.grants,"inert-alt",intent,home_delivery=self.capsule)

    def command(self,cmd):
        result=subprocess.run([self.node,str(self.t3/"apps/server/src/sobol/orgCli.ts"),str(self.db)],
                              input=portable.canonical(cmd),capture_output=True,check=True)
        return json.loads(result.stdout)

    def read(self, model="inert-alt"):
        env={**os.environ,"SOBOL_ORG_GIT_DIR":str(self.git),"SOBOL_HOME_ROUTE_POLICY":str(self.case.policy_path),"SOBOL_ORG_GRANTS_DIR":str(self.grants)}
        proc=subprocess.run([self.node,str(HERE/"qualification/home/boundary.mjs"),self.t3,self.db],env=env,
                            input=portable.canonical({"model":model,"provider":self.provider}),capture_output=True)
        if proc.returncode:
            self.fail(proc.stderr.decode()[-1800:])
        return json.loads(proc.stdout)

    def test_receiving_grant_material_and_obligation(self):
        saw=self.read()
        self.assertEqual(saw["status"],"ready")
        for required in (org_home.ACCEPTED,org_home.DUTY,self.case.selected["decision"]["oid"],self.case.home,self.order):
            self.assertIn(required,saw["prompt"])
        for excluded in (org_home.HISTORICAL,org_home.IRRELEVANT,org_home.RAW,"NEVER RAW","private-sibling-duty"):
            self.assertNotIn(excluded,saw["prompt"])
        self.assertEqual(self.read("inert"),{"status":"hold"})
        restricted=copy.deepcopy(self.case.policy)
        restricted["routes"]["inert-alt"]["contours"]=["public"]
        self.case.policy_path.write_bytes(portable.canonical(restricted))
        self.assertEqual(self.read(),{"status":"hold"})
        with self.assertRaises(home.Hold):
            home_launch.prepare(self.view,self.order,self.provider,1,"inert-alt",self.git,restricted,["ledger"])

    def test_coherent_withdrawn_selection_and_lost_anchor_hold(self):
        selected = self.capsule["context"]["materials"][0]
        approved = self.capsule["context"]["home"]
        repo = portable.Git(self.git)
        issued = next(self.grants.glob("*.json"))
        original = issued.read_bytes()
        record = json.loads(original)
        material = record["homeDelivery"]["context"]["materials"][0]
        material.update(id="old",text=org_home.HISTORICAL,
                        oid=repo.run("rev-parse",approved+":materials/old").decode().strip(),
                        decision=repo.run("rev-parse",approved+":decisions/old").decode().strip())
        self.assertNotEqual(material["decision"], selected["decision"])
        issued.write_bytes(portable.canonical(record))
        self.assertEqual(self.read(), {"status":"hold"})
        issued.write_bytes(original)
        self.assertEqual(self.read()["status"], "ready")
        name=repo.run("for-each-ref","--format=%(refname)","refs/sobol/home-deliveries/").decode().strip()
        self.assertTrue(name.startswith("refs/sobol/home-deliveries/"))
        repo.run("update-ref","-d",name)
        self.assertEqual(self.read(), {"status":"hold"})

    def test_changed_scope_and_modified_grant_bytes_hold(self):
        grantfile=next(self.grants.glob("*.json"))
        original=grantfile.read_bytes()
        changed=json.loads(original)
        changed["homeDelivery"]["context"]["materials"][0]["text"]="unregistered bytes"
        grantfile.write_bytes(portable.canonical(changed))
        self.assertEqual(self.read(),{"status":"hold"})
        grantfile.write_bytes(original)
        self.command({"op":"put","branch":"child","request":"duty-changed","expected":0,
                      "entity":{"kind":"obligation","key":org_home.DUTY,"state":"completed","parent":"work"}})
        self.assertEqual(self.read(),{"status":"hold"})


class DetachedOrderHome(NativeHomeDelivery):
    checkpoint_root = "work"

    def test_recursive_detachment_keeps_only_own_duties_and_requires_new_authorization(self):
        self.assertFalse(any(e["key"] in {"keeper","sibling","private-sibling-duty"} for e in self.view["entities"]))
        witness=next(e for e in self.view["entities"] if e.get("state")=="detached-home")
        fact=json.loads(witness["text"])
        self.assertEqual(witness["refs"],[{"kind":"home","oid":self.case.home}])
        self.assertEqual(fact["orderOrigin"],next(e["origin"] for e in self.view["entities"] if e["key"]=="work"))
        self.assertEqual(self.capsule["context"]["instance"],fact["ownerInstance"])
        self.assertIn("sourceOwnerAtCheckpoint",self.read()["prompt"])
        point=self.command({"op":"checkpoint","branch":"child","request":"cut-again","root":"work"})
        self.command({"op":"fork","branch":"grandchild","request":"grandoff","checkpoint":point["checkpoint"]})
        grand=self.command({"op":"view","branch":"grandchild"})
        next_order=next(e["id"] for e in grand["entities"] if e["key"]=="work")
        next_capsule=home_launch.prepare(grand,next_order,"another-provider",1,"inert-alt",self.git,self.case.policy,["ledger"])
        self.assertNotEqual(next_order,self.order)
        self.assertEqual(next_capsule["context"]["origin"],fact["ownerOrigin"])
        self.assertNotEqual(next_capsule["order"],self.capsule["order"])

    def test_new_route_and_reassigned_owner_revoke_old_delivery(self):
        order=next(e for e in self.view["entities"] if e["key"]=="work")
        links=[{"rel":l["rel"],"to":l["to"],**({"external":l["source"]} if l.get("external") else {})}
               for l in order["links"]]
        updated={"key":"work","kind":"order","parent":None,"links":links,"model":"inert"}
        self.command({"op":"put","branch":"child","request":"new-route","expected":0,"entity":updated})
        self.assertEqual(self.read(),{"status":"hold"})
        view=self.command({"op":"view","branch":"child"})
        with self.assertRaises(home.Hold):
            home_launch.prepare(view,self.order,"next-provider",1,"inert-alt",self.git,self.case.policy,["ledger"])
        refused=copy.deepcopy(self.case.policy)
        refused["routes"]["inert"]["contours"]=["public"]
        with self.assertRaises(home.Hold):
            home_launch.prepare(view,self.order,"next-provider",1,"inert",self.git,refused,["ledger"])
        self.command({"op":"put","branch":"child","request":"new-keeper","expected":1,
                      "entity":{"key":"replacement","kind":"matryoshka"}})
        self.command({"op":"put","branch":"child","request":"reassign","expected":2,
                      "entity":{**updated,"parent":"replacement","links":[]}})
        point=self.command({"op":"checkpoint","branch":"child","root":"work","request":"recut"})
        latest=self.command({"op":"export","checkpoint":point["checkpoint"]})
        self.assertTrue(any(e.get("state")=="detached-home-disabled" for e in latest["entities"]))
        self.assertFalse(any(r["kind"]=="home" for e in latest["entities"] for r in e["refs"]))
