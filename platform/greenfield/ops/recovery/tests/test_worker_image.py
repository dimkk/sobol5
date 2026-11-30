import gzip
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
import worker_image as image


class WorkerArchive(unittest.TestCase):
    def pack(self, *, compressed=True, wrong_root=False, alias=False):
        temp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive=temp/"worker.tar"
        entries={}
        def encode(x):
            return json.dumps(x,separators=(",",":")).encode()
        def add(raw,media):
            hashed=hashlib.sha256(raw).hexdigest()
            entries["blobs/sha256/"+hashed]=raw
            return {"digest":"sha256:"+hashed,"size":len(raw),"mediaType":media}
        layer=b"synthetic rootfs"
        packed=gzip.compress(layer) if compressed else layer
        desc=add(packed,"application/vnd.oci.image.layer.v1.tar"+("+gzip" if compressed else ""))
        config=add(encode({"os":"linux","architecture":"amd64","rootfs":{"type":"layers","diff_ids":[
              "sha256:"+hashlib.sha256(b"other" if wrong_root else layer).hexdigest()]}}),"application/vnd.oci.image.config.v1+json")
        manifest=add(encode({"schemaVersion":2,"config":config,"layers":[desc]}),"application/vnd.oci.image.manifest.v1+json")
        entries["index.json"]=encode({"schemaVersion":2,"manifests":[manifest]})
        entries["oci-layout"]=encode({"imageLayoutVersion":"1.0.0"})
        with tarfile.open(archive,"w") as tar:
            for name,raw in entries.items():
                hdr=tarfile.TarInfo(name)
                hdr.size=len(raw)
                tar.addfile(hdr,io.BytesIO(raw))
            if alias:
                hdr=tarfile.TarInfo("symlink")
                hdr.type=tarfile.SYMTYPE
                hdr.linkname="../outside"
                tar.addfile(hdr)
        return archive,config["digest"]

    def test_exact_image_and_platform_including_gzip_layer(self):
        for compress in (False,True):
            archive,pin=self.pack(compressed=compress)
            report=image.validate(archive,pin,"amd64")
            self.assertEqual((report["layers"],report["expandedBytes"]),(1,len(b"synthetic rootfs")))
            self.assertEqual(report["archiveSha256"],hashlib.sha256(archive.read_bytes()).hexdigest())
            with self.assertRaisesRegex(ValueError,"architecture"):
                image.validate(archive,pin,"arm64")

    def test_bad_layer_pinned_id_and_unsafe_archive(self):
        archive,pin=self.pack(wrong_root=True)
        with self.assertRaisesRegex(ValueError,"locked rootfs"):
            image.validate(archive,pin,"amd64")
        with self.assertRaisesRegex(ValueError,"image ID differs"):
            image.validate(archive,"sha256:"+"0"*64,"amd64")
        archive,pin=self.pack(alias=True)
        with self.assertRaisesRegex(ValueError,"unsupported or duplicate"):
            image.validate(archive,pin,"amd64")
