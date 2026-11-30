"""Save exact Actions artifacts in an unpublished evidence draft and read back every byte."""
import hashlib
import json
import os
import subprocess
import tempfile
import time
import urllib.parse
import zipfile
from pathlib import Path

REPO = "dimkk/sobol5"
API = f"repos/{REPO}"
REQUEST = json.loads(Path(__file__).with_name("candidate-request.json").read_text())
SOURCE = REQUEST["source"]
RUN = int(REQUEST["run"])
if not len(SOURCE) == 40 or any(c not in "0123456789abcdef" for c in SOURCE) or RUN < 1:
    raise ValueError("invalid archival subject")
TAG = f"evidence-only-h2-{SOURCE[:8]}-{RUN}"
TITLE = f"H2 raw Actions evidence · {SOURCE[:8]} · HOLD"
BODY = "Private draft for exact-byte retention. H2 qualification is incomplete. No release, installation approval, cutover, or owner acceptance."


def api(*args):
    return json.loads(subprocess.check_output(["gh", "api", *args]))


def download(endpoint, path, accept="application/vnd.github+json"):
    for attempt in range(5):
        with path.open("wb") as stream:
            result = subprocess.run(["gh", "api", "-H", "Accept: " + accept, endpoint], stdout=stream, stderr=subprocess.PIPE)
        if result.returncode == 0:
            return
        error = result.stderr.decode(errors="replace")
        transient = any(s in error for s in ("HTTP 429", "HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504", "unexpected EOF", "timeout"))
        if not transient or attempt == 4:
            raise RuntimeError(f"{endpoint}: {error.strip()}")
        time.sleep(2 ** attempt)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(value, message):
    if not value:
        raise ValueError(message)


def draft_id():
    releases = api("--paginate", "--slurp", f"{API}/releases?per_page=100")
    matches = [r for page in releases for r in page if r["tag_name"] == TAG]
    require(len(matches) <= 1, "ambiguous archive tag")
    if matches:
        release = matches[0]
    else:
        release = api("-X", "POST", f"{API}/releases", "-f", f"name={TITLE}", "-f", f"body={BODY}",
                      "-f", f"target_commitish={os.environ['GITHUB_SHA']}", "-f", f"tag_name={TAG}", "-F", "draft=true",
                      "-F", "prerelease=true", "-f", "make_latest=false")
    require(release["draft"] and release["prerelease"] and release["tag_name"] == TAG
            and release["name"] == TITLE, "unexpected evidence draft")
    capture = release["target_commitish"]
    require(len(capture) == 40 and all(c in "0123456789abcdef" for c in capture), "expected immutable capture commit")
    if capture == SOURCE:
        return release["id"]
    request = json.loads(subprocess.check_output(["gh", "api", "-H", "Accept: application/vnd.github.raw+json",
                         f"{API}/contents/recovery/h2-candidate-archive/candidate-request.json?ref={capture}"]))
    require(request["source"] == SOURCE and request["run"] == RUN, "capture commit points at another product run")
    return release["id"]


def save_asset(release_id, path, expected):
    release = api(f"{API}/releases/{release_id}")
    require(release["draft"] and release["tag_name"] == TAG, "cannot write outside the unpublished archival draft")
    matches = [a for a in release["assets"] if a["name"] == path.name]
    require(len(matches) <= 1, "ambiguous asset")
    if matches:
        asset = matches[0]
    else:
        name = urllib.parse.quote(path.name, safe="")
        asset = api("-X", "POST", "-H", "Content-Type: application/octet-stream", "--input", str(path),
                    f"https://uploads.github.com/{API}/releases/{release_id}/assets?name={name}")
    require(asset["size"] == path.stat().st_size and asset["state"] == "uploaded", f"size/state {path.name}")
    if asset.get("digest"):
        require(asset["digest"] == "sha256:" + expected, f"release digest {path.name}")
    returned = path.with_suffix(".readback")
    download(f"{API}/releases/assets/{asset['id']}", returned, "application/octet-stream")
    require(returned.stat().st_size == path.stat().st_size and digest(returned) == expected, f"readback {path.name}")
    returned.unlink()
    print(f"readback_verified {path.name} {asset['id']} sha256:{expected}", flush=True)
    return asset["id"]


def main():
    inventory_path = Path(__file__).with_name("candidate-request.json")
    request_id = digest(inventory_path)[:16]
    items = REQUEST["artifacts"]
    require(items and all(x["sha"] == SOURCE and x["run"] == RUN for x in items), "mixed source/run")
    release_id = draft_id()
    print(f"unpublished_draft_id {release_id}", flush=True)
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        receipts = root / f"raw-action-receipts-{request_id}.zip"
        with zipfile.ZipFile(receipts, "w", compression=zipfile.ZIP_STORED) as packed:
            for item in items:
                meta = api(f"{API}/actions/artifacts/{item['id']}")
                run = meta["workflow_run"]
                require(run["id"] == item["run"] and run["head_sha"] == item["sha"] and meta["name"] == item["name"]
                        and meta["digest"] == "sha256:" + item["zip"] and meta["size_in_bytes"] == item["bytes"],
                        f"Actions source identity {item['id']}")
                path = root / f"{item['sha'][:8]}_{item['run']}_{item['id']}_{item['name']}.zip"
                download(f"{API}/actions/artifacts/{item['id']}/zip", path)
                require(path.stat().st_size == item["bytes"] and digest(path) == item["zip"], f"ZIP {item['id']}")
                if "payload" in item or item["bytes"] > 32 << 20:
                    if "payload" in item:
                        member, checksum = item["payload"]
                        with zipfile.ZipFile(path) as archive, archive.open(member) as stream:
                            require(hashlib.file_digest(stream, "sha256").hexdigest() == checksum, f"payload {member}")
                        if "delivery" in item:
                            with zipfile.ZipFile(path) as archive:
                                delivery = json.loads(archive.read("delivery.json"))
                                require(delivery["tarSha256"] == checksum and delivery["generation"] == item["delivery"]["generation"]
                                        and delivery["tarBytes"] == archive.getinfo(member).file_size
                                        and delivery["extractorSha256"] == item["delivery"]["extractor"]
                                        and hashlib.sha256(archive.read("extract_kit.py")).hexdigest() == delivery["extractorSha256"],
                                        "installed delivery differs from externally pinned runtime, generation or extractor")
                    item["releaseAssetId"] = save_asset(release_id, path, item["zip"])
                else:
                    with zipfile.ZipFile(path) as archive:
                        require(archive.testzip() is None, f"receipt ZIP {item['id']}")
                    with path.open("rb") as f:
                        packed.writestr(zipfile.ZipInfo(path.name, date_time=(2026, 11, 30, 0, 0, 0)), f.read())
                    item["memberInReceiptPack"] = path.name
                path.unlink()
        manifest = root / f"verified-inventory-{request_id}.json"
        manifest.write_text(json.dumps({"status": "HOLD", "archiveDraftId": release_id,
                            "receiptPackAssetId": save_asset(release_id, receipts, digest(receipts)),
                            "receiptPackSha256": digest(receipts), "artifacts": items}, indent=2) + "\n")
        save_asset(release_id, manifest, digest(manifest))


if __name__ == "__main__":
    main()
