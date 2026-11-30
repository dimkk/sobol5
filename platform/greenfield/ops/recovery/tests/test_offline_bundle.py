import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import offline_bundle as b


class OfflineDelivery(unittest.TestCase):
    def test_positive_extract_and_trust_mismatch_and_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            def package(name,link="../modules/x"):
                a=root/name
                with tarfile.open(a,"w:gz") as tar:
                    runtime=b'{"schema":"fixture"}'
                    kit=json.dumps({"format":"sobol.offline-engineering-kit.v1","generation":hashlib.sha256(runtime).hexdigest()}).encode()
                    files={"generation/runtime.json":runtime,"generation/modules/x":b"x","README.md":b"fixture","kit.json":kit,
                           "licenses/LICENSE":b"fixture","offline-install.json":b"{}","toolchain/old":b"data","platform/greenfield/ops/tool":b"tool"}
                    for k,v in files.items():
                        e=tarfile.TarInfo(k);e.mode=0o400;e.size=len(v);tar.addfile(e,io.BytesIO(v))
                    e=tarfile.TarInfo("generation/bin/test");e.type=tarfile.SYMTYPE;e.linkname=link;tar.addfile(e)
                return a
            archive=package("good.tgz")
            destination=root/"install"
            with self.assertRaisesRegex(ValueError,"digest"):
                b.extract(archive,"0"*64,destination)
            self.assertFalse(destination.exists())
            record=b.extract(archive,b.sha(archive),destination)
            self.assertEqual((destination/"generation/bin/test").read_bytes(),b"x")
            self.assertEqual(record["uncompressedRegularBytes"],sum(f.stat().st_size for f in destination.rglob("*")
                                                                  if f.is_file() and not f.is_symlink()))
            with self.assertRaisesRegex(ValueError,"new destination"):
                b.extract(archive,b.sha(archive),destination)
            bad=package("bad.tgz","../../../outside")
            with self.assertRaisesRegex(ValueError,"escapes"):
                b.extract(bad,b.sha(bad),root/"bad")
            self.assertFalse((root/"bad").exists())
            for name,link in (("missing","../modules/absent"),("cycle","test")):
                bad=package(name+".tgz",link)
                with self.assertRaises((ValueError,OSError,RuntimeError)):
                    b.extract(bad,b.sha(bad),root/name)
                self.assertFalse((root/name).exists())
