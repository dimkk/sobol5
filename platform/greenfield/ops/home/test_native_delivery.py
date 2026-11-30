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
        cp=create("checkpoint",branch="base",request="cut",root="keeper")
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
        env={**os.environ,"SOBOL_HOME_ROUTE_POLICY":str(self.case.policy_path),"SOBOL_ORG_GRANTS_DIR":str(self.grants)}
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
