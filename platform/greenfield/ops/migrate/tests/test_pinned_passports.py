import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE/"legacy"))
import pinned_passports as p


def oid(data):
    return hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()


class Passports(unittest.TestCase):
    dataset="e59949f5-e71a-4739-bebe-e55643431429"

    def packet(self, rows):
        pins={(repo,home):("1"*40,oid(data)) for (repo,home),data in rows.items()}
        return p.build(self.dataset,pins,rows)

    def test_historical_yaml_unknown_fields_and_independent_locator(self):
        ds={("s/a","matryoshkas/shared"):b"id: root\npurpose: technical mission: offline\nmodel: DO-NOT-COPY\n"
                  b"children: [worker, absent]\nunknown: {command: RUN-CANARY}\n",
            ("s/a","matryoshkas/other"):b"id: worker\nparent: root\n",
            ("s/b","matryoshkas/shared"):b"id: other\nparent: root\n"}
        nodes,parents,stats=self.packet(ds)
        self.assertEqual((len(nodes),len(parents),stats["legacyPurpose"],stats["unresolvedRelations"]),(3,2,1,1))
        out=json.dumps(nodes)
        self.assertNotIn("RUN-CANARY",out)
        self.assertNotIn("DO-NOT-COPY",out)
        self.assertNotIn("matryoshkas/",out)
        root=next(x for x in nodes.values() if len(x["relations"])==2)
        self.assertEqual([(x["ordinal"],x["resolution"]) for x in root["relations"]],[(0,"resolved"),(1,"unresolved")])
        ds[("s/a","matryoshkas/other")]+=b"version: 2\n"
        after=self.packet(ds)[0]
        self.assertEqual(set(nodes),set(after))
        self.assertEqual(sum(nodes[k]!=v for k,v in after.items()),1)

    def test_cycles_duplicate_fields_and_reference_safety(self):
        rows={("s/a","matryoshkas/x"):b"id: x\nparent: y\n",("s/a","matryoshkas/y"):b"id: y\nparent: x\n",
              ("s/a","matryoshkas/bad"):b"id: first\nid: second\n",
              ("s/a","matryoshkas/unsafe"):b"secret: &a [a, b]\ntoken: *a\n",
              ("s/a","matryoshkas/tag"):b"thing: !!python/object/apply:os.system [false]\n"}
        _,parents,counts=self.packet(rows)
        self.assertEqual((parents, counts["cyclicParents"],counts["unparsed"]),({},2,3))

    def test_immutable_local_git_reads_only_the_technical_passport(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); repo=root/"source"; home="matryoshkas/example"
            d=repo/home; d.mkdir(parents=True)
            raw=b"id: one\nparent: null\n"
            (d/"MATRYOSHKA.yaml").write_bytes(raw)
            (d/"active-secrets.env").write_bytes(b"NOT-A-PASSPORT")
            def git(*args):
                return subprocess.check_output(["git","-C",repo,*args],stderr=subprocess.DEVNULL).decode().strip()
            git("init","-q"); git("add",".")
            git("-c","user.name=Fixture","-c","user.email=f@example.invalid","commit","-qm","fixture")
            pin=git("rev-parse","HEAD")
            expected={("s/a",home):(pin,oid(raw))}
            (d/"MATRYOSHKA.yaml").write_text("id: working-copy-change")
            self.assertEqual(p.git_rows({"s/a":str(repo)},expected),{("s/a",home):raw})
            self.assertEqual(p.git_coverage({"s/a":str(repo)},expected)["matchingPins"],1)
            unlisted=repo/"matryoshkas/unlisted"
            unlisted.mkdir()
            (unlisted/"MATRYOSHKA.yaml").write_text("id: other")
            git("add","matryoshkas/unlisted")
            git("-c","user.name=Fixture","-c","user.email=f@example.invalid","commit","-qm","another home")
            newer={("s/a",home):(git("rev-parse","HEAD"),oid(raw))}
            self.assertEqual(p.git_coverage({"s/a":str(repo)},newer)["unlistedOrDifferent"],1)
            supplied=root/"transport"
            row={"repo":"s/a","home":home,"ref":pin,"oid":oid(raw),"b64":base64.b64encode(raw).decode()}
            supplied.write_text(json.dumps(row)+"\n")
            self.assertEqual(p.connector_rows(supplied,expected),p.git_rows({"s/a":str(repo)},expected))
            row["b64"]=base64.b64encode(b"wrong").decode()
            supplied.write_text(json.dumps(row))
            with self.assertRaisesRegex(ValueError,"Git object"):
                p.connector_rows(supplied,expected)
            supplied.write_text("")
            with self.assertRaisesRegex(ValueError,"missing"):
                p.connector_rows(supplied,expected)
            private_inventory=json.dumps({"repositories":[{"repository":"s/a","source_commit":pin,"roles":[
                {"home":home,"passport_blob_sha":oid(raw),"declared_children":["other"]}]}]}).encode()
            self.assertEqual(p.assertion_coverage(private_inventory,{("s/a",home):raw})["inventoryOnlyAssertions"],1)
