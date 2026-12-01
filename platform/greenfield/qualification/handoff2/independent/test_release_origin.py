"""Read back an authenticated trace and exercise substitutions without running product or signing."""
from pathlib import Path
import copy
import hashlib
import io
import json
import unittest
import tarfile
import tempfile
import zipfile

from review_lifecycle_transfer import action_anchors, assigned_origin, read_origin_actions, unpack_original

def check_genuine_origin():
    source,number=assigned_origin()
    run,job,art,log=read_origin_actions(number)
    records=[]
    for line in log.decode("utf-8-sig").splitlines():
        content=line.partition(" ")[2]
        if not content.startswith("{"):
            continue
        try:
            row=json.loads(content)
        except ValueError:
            continue
        if isinstance(row,dict) and set(row)=={"manifest","profile","receiptCount","subject"}:
            records.append(row)
    if len(records)!=1:
        raise AssertionError("genuine freeze did not emit one original anchor tuple")
    anchors=records[0]
    ori={"format":"sobol.h2.lifecycle-origin.v1","repository":"dimkk/sobol5","source":source,
         "originRun":number,"originAttempt":1,"workflow":".github/workflows/candidate.yml","jobs":{"freeze":job["id"]},
         "anchors":anchors,"artifacts":{"frozen":{"id":art["id"],"name":art["name"],"zipBytes":art["size_in_bytes"],"zipSha256":art["digest"][7:]}}}
    values=[ori,run,job,art,log]
    def check(v):
        return action_anchors(*v,expected_source=source,expected_run=number)
    if check(values)!=anchors:
        raise AssertionError("genuine freeze did not authenticate")
    controls=[]
    def reject(name, change):
        altered=copy.deepcopy(values);change(altered)
        try:
            check(altered)
        except (ValueError,TypeError,KeyError):
            controls.append(name)
        else:
            raise AssertionError(name)
    reject("foreign run",lambda v:(v[0].update(originRun=123),v[1].update(id=123)))
    reject("foreign source",lambda v:(v[0].update(source="0"*40),v[1].update(head_sha="0"*40),v[2].update(head_sha="0"*40),v[3]["workflow_run"].update(head_sha="0"*40)))
    reject("foreign repo",lambda v:v[1]["repository"].update(id=1))
    reject("unsuccessful freeze",lambda v:v[2].update(conclusion="failure"))
    reject("freeze from a different run",lambda v:v[2].update(run_id=123))
    reject("different attempt",lambda v:v[2].update(run_attempt=2))
    reject("unrelated emitting workflow",lambda v:v[1].update(workflow_id=1))
    reject("wrong branch",lambda v:v[1].update(head_branch="other"))
    reject("mismatched uploader id",lambda v:v[3].update(id=v[3]["id"]+1))
    reject("foreign archive repository",lambda v:v[3]["workflow_run"].update(repository_id=1))
    reject("archive from another run",lambda v:v[3]["workflow_run"].update(id=123))
    reject("replaced outer digest",lambda v:v[0]["artifacts"]["frozen"].update(zipSha256="0"*64))
    reject("archive outside upload step",lambda v:v[3].update(created_at="2001-01-01T00:00:00Z"))
    reject("altered local subject",lambda v:v[0]["anchors"].update(subject="0"*64))
    reject("altered local manifest",lambda v:v[0]["anchors"].update(manifest="0"*64))
    reject("ambiguous stdout",lambda v:v.__setitem__(4,v[4]+v[4]))
    reject("earlier issue or missing stdout",lambda v:v.__setitem__(4,b""))
    def populated(v):
        was=v[0]["anchors"].copy();v[0]["anchors"]["receiptCount"]=1
        v[4]=v[4].replace(json.dumps(was,sort_keys=True).encode(),json.dumps(v[0]["anchors"],sort_keys=True).encode())
    reject("nonempty original freeze",populated)
    assert len(controls)==18
    print("Authenticated source, run and original anchors match; rejected",len(controls),"metadata substitutions:",run["head_sha"],run["id"])


def archive_controls():
    with tempfile.TemporaryDirectory() as work:
        d=Path(work);a=d/"h2-release-subject.tar";z=d/"h2-release-subject.zip"
        body=b"abcdefgh"
        with tarfile.open(a,"w") as t:
            info=tarfile.TarInfo("anchors.json");info.size=len(body);t.addfile(info,io.BytesIO(body))
        with zipfile.ZipFile(z,"w",compression=zipfile.ZIP_DEFLATED) as out:
            out.write(a,a.name)
        pin={"zipBytes":z.stat().st_size,"zipSha256":hashlib.sha256(z.read_bytes()).hexdigest()}
        unpack_original(d,d/"good",pin)
        assert (d/"good/anchors.json").read_bytes()==body
        original=a.read_bytes(); a.write_bytes(bytes([original[0]^1])+original[1:])
        try:unpack_original(d,d/"other",pin)
        except ValueError:pass
        else:raise AssertionError("independently substituted equal-length TAR")
        # A mutually consistent, reissued outer archive and inner TAR still cannot replace the original ZIP.
        with tarfile.open(a,"w") as archive:
            body=b'{"manifest":"different","producer":"self-issued"}'
            info=tarfile.TarInfo("anchors.json");info.size=len(body);archive.addfile(info,io.BytesIO(body))
        with zipfile.ZipFile(z,"w",compression=zipfile.ZIP_DEFLATED) as other:
            other.write(a,a.name)
        try:unpack_original(d,d/"other-zip",pin)
        except ValueError:pass
        else:raise AssertionError("a self-issued complete archive replaced the authenticated original")
        print("Rejected post-bind ZIP and raw TAR substitutions")

class ReleaseOriginControls(unittest.TestCase):
    def test_authentic_normal_freeze_and_eighteen_substitutions(self):
        check_genuine_origin()

    def test_authenticated_zip_and_two_substitutions(self):
        archive_controls()


if __name__=="__main__":
    unittest.main()
