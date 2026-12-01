import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path.cwd()
pins = json.loads((ROOT / "control/recovery/95848-qualification/assessment-inputs.json").read_text())
source = ROOT / "source/platform/greenfield/ops/release"
renderer = ROOT / "control/recovery/h2-consolidation/20261201-31fa/tools/render_assessment.py"
output = ROOT / "public"
output.mkdir()
digest = lambda data: hashlib.sha256(data).hexdigest()


def checked(path, expected):
    data = path.read_bytes()
    if digest(data) != expected:
        raise ValueError(f"{path.name} SHA-256 differs")
    return data


with tempfile.TemporaryDirectory() as work:
    where = Path(work)
    section = "repos/dimkk/sobol5/actions/artifacts/" + str(pins["artifact"])
    metadata = json.loads(subprocess.check_output(["gh", "api", section]))
    assert metadata["name"] == "h2-release-assessment"
    assert metadata["workflow_run"]["id"] == pins["run"]
    assert metadata["workflow_run"]["head_sha"] == pins["source"]
    assert metadata["size_in_bytes"] == pins["zipBytes"] and not metadata["expired"]
    assert metadata["digest"] == "sha256:" + pins["zipSha256"]
    archive = where / "original.zip"
    with archive.open("wb") as file:
        subprocess.run(["gh", "api", section + "/zip"], stdout=file, check=True)
    with archive.open("rb") as file:
        assert hashlib.file_digest(file, "sha256").hexdigest() == pins["zipSha256"]
    assert archive.stat().st_size == pins["zipBytes"]
    with zipfile.ZipFile(archive) as outer:
        assert outer.namelist() == ["h2-release-assessed.tar"]
        with outer.open("h2-release-assessed.tar") as inner, tarfile.open(fileobj=inner, mode="r|*") as data:
            data.extractall(where / "review", filter="data")
    review = where / "review"
    directory = review / "dossier"
    expected = checked(review / "assessment.json", pins["assessment"])
    manifest = checked(directory / "manifest.json", pins["manifest"])
    trust = checked(review / "engineering-trust.json", pins["trust"])
    assert json.loads(manifest)["subject"] == pins["subject"]
    sys.path.insert(0, str(source))
    from assess import assess, canonical, H2_PROFILE
    calculated = assess(directory, pins["manifest"], review / "engineering-trust.json", pins["trust"], H2_PROFILE)
    assert canonical(calculated) == expected
    assert calculated["registry"] == pins["registry"]
    checked(renderer, pins["rendererSha256"])
    subprocess.run([sys.executable, "-B", str(renderer),
                    "--registry", str(source / "h2-registry.json"),
                    "--assessment", str(review / "assessment.json"),
                    "--assessment-sha256", pins["assessment"],
                    "--manifest", str(directory / "manifest.json"),
                    "--trust", str(review / "engineering-trust.json"), "--receipts", str(directory / "receipts"),
                    "--output", str(output / "release-gate.md")], check=True)
    for name, content in (("assessment.json", expected), ("manifest.json", manifest), ("engineering-trust.json", trust)):
        (output / name).write_bytes(content)
for name in ("assessment.json", "manifest.json", "engineering-trust.json", "release-gate.md"):
    data = (output / name).read_bytes()
    assert len(data) < 150000
    encoded = base64.b64encode(data).decode("ascii")
    pieces = [encoded[pos:pos + 3200] for pos in range(0, len(encoded), 3200)]
    for pos, part in enumerate(pieces, 1):
        print(f"H2_PUBLIC {name} {pos} {len(pieces)} {digest(data)} {part}")
