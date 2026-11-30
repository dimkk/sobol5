"""Actual Node transformations and signatures; the separate hosted trial owns native T3/worker proof."""
import base64
import csv
import io
import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import audit_trial as x


class SyntheticDomainProducer(unittest.TestCase):
    def test_one_native_grant_per_action_digest(self):
        # Run the production migration's exact DDL. Its constraint survives a new invocation ID.
        patch=(x.PACKAGE/"patches/t3/0001-sobol-binding.patch").read_text()
        migration="\n".join(line[1:] for line in patch.splitlines() if line.startswith("+"))
        statement=migration.split("sql`CREATE TABLE sobol_tool_reservations (",1)[1].split("`",1)[0]
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE sobol_tool_reservations ("+statement)
            def reserve(invocation,command):
                action=x.digest(["shell",command])
                db.execute("INSERT INTO sobol_tool_reservations VALUES ('audit',1,?,?)",(invocation,action))
            reserve("x1_first_report","node produce.mjs")
            with self.assertRaises(sqlite3.IntegrityError):
                reserve("x1_rebuild","node produce.mjs")
            db.execute("DELETE FROM sobol_tool_reservations")
            for i,(tool,command) in enumerate(x.AuditModel.actions):
                self.assertEqual(tool,"shell")
                reserve(str(i),command)
            self.assertEqual(db.execute("SELECT count(*) FROM sobol_tool_reservations").fetchone()[0],5)
            with self.assertRaises(sqlite3.IntegrityError):
                reserve("replay",x.REBUILD)

    def test_fresh_products_partial_write_and_signed_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            work=root/"workspace"
            work.mkdir()
            output=root/"export"
            output.mkdir()
            (work/"produce.mjs").write_bytes((x.HERE/"produce.mjs").read_bytes())
            primary=(x.PILOT/"source/evidence.xhtml").read_bytes()
            (work/"evidence.xhtml").write_bytes(primary)
            (work/"case.json").write_text(json.dumps({"subject":x.grade.SUBJECT,"period":x.grade.PERIOD}))
            secret,public=x.grader.keys(root)
            def run(*args):
                return subprocess.run(args,cwd=work,text=True,capture_output=True,check=True).stdout.strip()
            def export(_verb,_id,_generation,_dash,*args):
                return run(*args)
            def signed():
                return x.frozen_product(("test","1"),output,secret,"synthetic-order",x.freeze.sha(primary))
            with patch.object(x.worker_probe,"cli",side_effect=export):
                (work/"policy.json").write_text('{"confirmation":"latest-support"}')
                with self.assertRaises(subprocess.CalledProcessError):
                    run("/bin/sh","-ec",x.REBUILD)
                self.assertFalse((work/"product").exists())
                run("/bin/sh","-ec",x.DRAFT)
                before=signed()
                self.assertEqual(before["body"]["verdict"]["decision"],"repair")
                run("/bin/sh","-ec",x.FIX)
                # A crash between two output renames cannot be certified as a completed revision.
                (work/"product/annex.csv").write_text("part of a different revision\n")
                with self.assertRaises(subprocess.CalledProcessError):
                    signed()
                with self.assertRaises(subprocess.CalledProcessError):
                    run("/bin/sh","-ec",x.DRAFT)
                run("/bin/sh","-ec",x.REBUILD)
                after=signed()
                self.assertEqual(after["body"]["verdict"]["decision"],"fixture_pass")
                self.assertNotEqual(before["body"]["artifact"],after["body"]["artifact"])
                run("node","produce.mjs")
                self.assertEqual(signed(),after)
                for receipt in (before,after):
                    x.verify.openssl(x.freeze.canonical(receipt["body"]),public,base64.b64decode(receipt["signature"]))
                index={r["placement"]:r for r in csv.DictReader(io.StringIO((work/"product/annex.csv").read_text()))}
                self.assertEqual((index["P2"]["confirmed"],index["P2"]["confirmed_locator"]),("1","evidence.xhtml#s2"))
                changed=primary.decode().replace("<td>P2</td><td>signed</td><td>1</td>","<td>P2</td><td>signed</td><td>0</td>")
                (work/"evidence.xhtml").write_text(changed)
                with self.assertRaises(subprocess.CalledProcessError):
                    run("/bin/sh","-ec",x.REBUILD)
                run("node","produce.mjs")
                adjusted={r["placement"]:r for r in csv.DictReader(io.StringIO((work/"product/annex.csv").read_text()))}
                self.assertEqual(adjusted["P2"]["confirmed"],"0")
                self.assertIn('id="confirmed">3<',(work/"product/conclusion.xhtml").read_text())
