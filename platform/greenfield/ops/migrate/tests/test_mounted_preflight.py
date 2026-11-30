import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
import mounted_preflight as p


def exercise():
    with tempfile.TemporaryDirectory() as tmp:
        scratch=Path(tmp); root=scratch/"mounted";root.mkdir()
        work=root/"declared-repo";work.mkdir()
        def git(*args):
            subprocess.run(["git","-C",work,*args],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        git("init","-q")
        git("config","remote.origin.url","https://unused.invalid/PRIVATE-GIT-CONFIG-CANARY")
        tracked=work/"file"
        tracked.write_text("old");git("add",".")
        git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm","initial")
        tracked.write_text("later private local bytes")
        (work/"untracked").write_text("surprise")
        config=root/"settings.json"
        config.write_text('{"accessToken":"DO-NOT-READ-OR-PUBLISH"}')
        config.chmod(0)
        main=root/"current.sqlite"
        other=root/"unknown.sqlite"
        with sqlite3.connect(other) as unknown:
            unknown.execute("CREATE TABLE unrelated(private_value TEXT)")
        db=sqlite3.connect(main)
        try:
            db.executescript("""PRAGMA journal_mode=WAL; PRAGMA wal_autocheckpoint=0;
                CREATE TABLE orchestration_events(id);
                CREATE TABLE sobol_bindings(work_order_id);
                CREATE TABLE sobol_model_attempts(state); CREATE TABLE sobol_tool_reservations(work_order_id,invocation_id);
                CREATE TABLE sobol_delegation_grants(state,units,returned);
                CREATE TABLE sobol_org_events(branch,subject,rev,kind,value);
                CREATE TABLE sobol_org_versions(digest,body);
                CREATE TABLE sobol_org_branches(base,imported);""")
            db.execute("INSERT INTO orchestration_events VALUES (1)")
            db.execute("INSERT INTO sobol_model_attempts VALUES ('unknown')")
            db.execute("INSERT INTO sobol_delegation_grants VALUES ('active',5,2)")
            for i,kind in enumerate(("effect","lease","authority","budget")):
                body=json.dumps({"kind":kind,"state":"active"})
                sha=hashlib.sha256(body.encode()).hexdigest()
                db.execute("INSERT INTO sobol_org_versions VALUES (?,?)",(sha,body))
                db.execute("INSERT INTO sobol_org_events VALUES ('fixture',?,?,'put',?)",(kind,i+1,sha))
            db.commit()
            assert Path(str(main)+"-wal").stat().st_size>0
            def fingerprint():
                return {f.relative_to(root):(f.stat().st_ino,f.stat().st_size,f.stat().st_mtime_ns)
                        for f in root.rglob("*") if f.is_file()}
            prev=fingerprint()
            manifest={"format":"sobol.closed-mount-input/v1","repositories":["declared-repo"],
                      "databases":["current.sqlite","unknown.sqlite"],
                      "configReferences":[{"role":"t3-settings","path":"settings.json"},
                                          {"role":"provider-credential-reference","path":"missing-ref"}]}
            original=p.discover_git.Scan.run
            def check_output(scan,*args,**kwargs):
                output=original(scan,*args,**kwargs)
                assert b"PRIVATE-GIT-CONFIG-CANARY" not in output
                return output
            with patch.object(p.discover_git.Scan,"run",check_output):
                report=p.inspect(root,manifest,HERE.parents[1]/"candidate.lock.json",scratch)
            assert fingerprint()==prev
            assert len(list(scratch.iterdir()))==1
        finally:
            db.close()
            config.chmod(0o600)
    return report


class MountedPreflight(unittest.TestCase):
    def test_closed_mount_real_wal_and_dirty_and_unknown_sources(self):
        report=exercise()
        stats=report["counts"]
        self.assertEqual((stats["verifiedT3Backups"],stats["unqualifiedDatabases"],stats["orchestrationFacts"]),(1,1,1))
        self.assertEqual((stats["unstagedPaths"],stats["untrackedPaths"]),(1,1))
        self.assertEqual(stats["unclosedGrantUnits"],3)
        for kind in ("Effect","Lease","Authority","Budget"):
            self.assertEqual(stats["unresolved"+kind+"Records"],1)
        self.assertEqual((stats["regularConfigReferences"],stats["missingConfigReferences"]),(1,1))
        self.assertFalse(report["productionActivated"] or report["declaredApplicationConfigValuesRead"])
        self.assertIn("unknown_changing_or_unreadable_database",report["gaps"])
        self.assertIn("current_remote_refs_unobserved",report["gaps"])
        self.assertNotIn("DO-NOT-READ",json.dumps(report))
        self.assertEqual(report["decision"],"hold")

    def test_scope_must_remain_outside_writable_scratch_and_symlink_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"mount";root.mkdir();(root/"out").symlink_to(Path(tmp))
            with self.assertRaisesRegex(ValueError,"symlink"):
                p.declared(root,"out/db")
            with self.assertRaisesRegex(ValueError,"relative"):
                p.declared(root,"../other")
            with self.assertRaisesRegex(ValueError,"outside source"):
                p.inspect(root,{},root/"never",root)


if __name__=="__main__":
    print(json.dumps(exercise(),sort_keys=True))
