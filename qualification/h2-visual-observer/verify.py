"""Review a retained installed Chromium session for PERF-04; issue only a witnessed failure."""
import copy
import hashlib
import io
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import zipfile
import zlib

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "platform/greenfield/ops/release"))
from assess import H2_PROFILE, canonical, object_record, require, sha, validate_h2_delivery

CASE = "PERF-04"
SHOTS = ("L1-desktop", "L1-graph", "L1-table", "L2-module", "L3-desktop", "L3-inactive",
         "historical-time", "historical-checkpoint", "mobile-reduced-2D")
CHECKS = {"realCameraUpdates", "input", "interactiveCamera", "reducedMotionIdle", "recursiveInactive",
          "mobileFallback", "wire", "boot", "heap", "soakHeap"}
LIMITS = {"responseFrameBytes":65536, "assembledInitialBytes":524288, "inputP95Ms":150,
          "visibleFps":30, "heapMiB":350, "heapGrowthMiB":30}

def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args]).decode().strip()

def num(value):
    require(type(value) in (float, int) and math.isfinite(value), "invalid measurement")
    return value

def stats(record, count=None, minimum=1):
    n = record["count"]
    require(type(n) is int and n >= minimum and (count is None or n == count), "wrong sample count")
    q = [num(record[k]) for k in ("min","p50","p95","p99","max")]
    require(q == sorted(q) and q[0] >= 0, "invalid sample quantiles")
    return n

def read_zip(path, names):
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        require(len(members) == len(names) and {m.filename for m in members} == names and
                all(0 < m.file_size < 8 * 1024**2 for m in members), "incomplete or unexpected primary members")
        return {m.filename:archive.read(m) for m in members}

def check_png(raw, viewport):
    require(raw.startswith(b"\x89PNG\r\n\x1a\n"), "invalid PNG")
    i = 8
    types = []
    while i < len(raw):
        length, = struct.unpack_from(">I", raw, i)
        key = raw[i+4:i+8]
        end = i+8+length
        require(end+4 <= len(raw) and zlib.crc32(raw[i+4:end]) == int.from_bytes(raw[end:end+4], "big"),
                "truncated PNG or bad CRC")
        if not types:
            require(key == b"IHDR" and length == 13 and
                    struct.unpack_from(">II", raw, i+8) == (viewport["width"], viewport["height"]), "wrong image viewport")
        types.append(key)
        i = end+4
    require(types.count(b"IHDR") == types.count(b"IEND") == 1 and types[-1] == b"IEND" and b"IDAT" in types,
            "incomplete image")

def inspect(report, heap, seed, receipt, dossier, members):
    require(report["schemaVersion"] == "sobol.office-browser-profile.v1" and report["limits"] == LIMITS and
            set(report["checks"]) == CHECKS and all(type(v) is bool for v in report["checks"].values()), "different profile")
    require(report["nodes"] == 500 and report["seed"] == seed["seed"] == 4387 and report["scope"] == seed["scope"] and
            report["readPoint"] == seed["lastCommitSeq"] and type(report["readPoint"]) is int and report["readPoint"] >= 503,
            "different seeded live projection")
    people = [seed["advisor"],seed["guardian"],seed["deep"],*seed["workers"]]
    require(len(people) == len(set(people)) == 500 and all(type(v) is str and v for v in people) and
            seed["mutationCount"] == 503 and seed["module"] != seed["nested"] and
            report["heapDataset"] == {"permanent":500,"entities":503}, "incomplete installed fixture")
    stats(seed["seedCommandMs"],503)
    hw, view = report["hardware"], {"width":1440,"height":900}
    require(hw["viewport"] == view and hw["deviceScaleFactor"] == 1 and hw["visibleState"] == "visible" and
            hw["network"] == "isolated host loopback" and hw["arch"] == "x64" and
            all(isinstance(hw[k],str) and hw[k] for k in ("os","cpu","browser")) and hw["logicalCpus"] > 0 and
            hw["ramBytes"] > 0 and hw["gpu"]["renderer"] and "WebGL 2" in hw["gpu"]["version"] and
            hw["gpu"]["dpr"] == 1, "missing foreground hardware declaration")
    require(receipt["requestedVisualProfile"] == {"nodes":500,"soakMinutes":120} and
            type(receipt["modelAttemptDelta"]) is int and type(receipt["physicalProviderRequests"]) is int and
            receipt["modelAttemptDelta"] == receipt["physicalProviderRequests"] == 0, "wrong execution or provider use")
    require([s["name"] for s in report["shots"]] == list(SHOTS) and set(dossier["screenshots"]) == set(SHOTS),
            "missing view coverage")
    for s in report["shots"]:
        n=s["name"]
        vp = {"width":390,"height":844} if n == "mobile-reduced-2D" else view
        require(s["viewport"] == vp and s["file"] == n+".png", "wrong view metadata")
        raw=members[s["file"]]
        check_png(raw,vp)
        item=dossier["screenshots"][n]
        require(s["sha256"] == sha(raw) == item["sha256"] and item["file"] == s["file"] and
                item["sourceReportSha256"] == receipt["reportSha256"], "mismatched render")
    counts = {field:stats(report[field],n,lo) for field,n,lo in (
        ("keyboardToPaintMs",40,40),("interactiveDrawIntervalsMs",None,20),("frameIntervalsMs",None,20),
        ("fixedReadMs",20,20),("fixedReadBytes",20,20),("browserRpcMs",None,1),("browserFrameBytes",None,1))}
    draws = report["interactiveDrawIntervalsMs"]
    fps = num(report["interactiveDrawFps"])
    require(fps > 0 and draws["min"] <= 1000/fps <= draws["max"] and
            math.isclose(1000/report["frameIntervalsMs"]["p50"], num(report["refreshFps"]), rel_tol=1e-8),
            "invalid draw or separate refresh clock")
    mobile=report["mobile"]
    require(mobile["viewport"] == 390 and mobile["canonicalRows"] > 0 and type(mobile["horizontalOverflow"]) is bool,
            "missing phone table test")
    samples=report["soak"]["samples"]
    require(report["soak"]["minutes"] == len(samples) == 120 and heap["samples"] == samples and heap["hardware"] == hw,
            "missing or different 120-minute sample history")
    prior=0
    for i, sample in enumerate(samples,1):
        elapsed=num(sample["elapsedSeconds"])
        require(sample["minute"] == i and elapsed > prior and elapsed >= 60*i-1 and num(sample["usedMiB"]) > 0 and
                num(sample["embedderMiB"]) >= 0 and num(sample["backingMiB"]) >= 0 and type(sample["wsOpen"]) is int,
                "discontinuous real-time heap measurement")
        prior=elapsed
    require(prior <= num(receipt["elapsedSeconds"])+1 and math.isclose(samples[-1]["usedMiB"]-samples[14]["usedMiB"],
            report["soak"]["delta15to120MiB"],abs_tol=1e-7), "soak duration or growth differs")
    values={"realCameraUpdates":counts["keyboardToPaintMs"]==40,
            "input":report["keyboardToPaintMs"]["p95"]<=150, "interactiveCamera":fps>=30,
            "mobileFallback":not mobile["horizontalOverflow"] and mobile["canonicalRows"]>0,
            "wire":0<report["maxOfficeFrameBytes"]<=65536 and report["fixedReadBytes"]["max"]<=65536,
            "boot":0<report["bootReplyBytes"]<=524288,"heap":0<report["heapAtStart"]["usedMiB"]<=350,
            "soakHeap":all(s["usedMiB"]<=350 for s in samples) and report["soak"]["delta15to120MiB"]<=30}
    require(all(report["checks"][k] is v for k,v in values.items()) and
            report["checks"]["reducedMotionIdle"] and report["checks"]["recursiveInactive"], "reported checks differ")
    # This mandate can attest a measured animation failure. It cannot certify unmeasured usability or every positive case.
    require(fps < LIMITS["visibleFps"] and all(v for k,v in values.items() if k != "interactiveCamera"),
            "no isolated measured PERF-04 animation failure")
    return {"permanent":500,"visibleEntities":503,"keyboardInputs":40,"inputP95Ms":report["keyboardToPaintMs"]["p95"],
            "drawIntervals":counts["interactiveDrawIntervalsMs"],"interactiveFps":fps,"visibleTargetFps":30,
            "refreshFps":report["refreshFps"],"fixedReads":20,"screenshots":len(SHOTS),"minutes":120,
            "soakGrowthMiB":report["soak"]["delta15to120MiB"],"heapAtStartMiB":report["heapAtStart"]["usedMiB"],
            "bootReplyBytes":report["bootReplyBytes"],"maxOfficeFrameBytes":report["maxOfficeFrameBytes"],
            "hardware":hw,"checks":report["checks"],"modelAttemptDelta":0,"physicalProviderRequests":0}

def witness(plan, work):
    primary="installed-office-browser-visual"
    provenance=json.loads((work/"origin.json").read_bytes()); run,job,art=map(provenance.__getitem__,("run","job","artifact"))
    pin=plan["archives"][primary]
    require(run["repository"]["full_name"]==plan["repo"] and run["id"]==job["run_id"]==plan["run"] and
            run["head_sha"]==job["head_sha"]==plan["source"] and run["path"]==plan["workflow"] and
            job["run_attempt"]==plan["attempt"] and job["id"]==plan["job"] and job["name"]==plan["jobName"] and
            job["status"]=="completed" and job["conclusion"]=="failure" and art["workflow_run"]["id"]==run["id"] and
            art["workflow_run"]["head_sha"]==plan["source"] and not art["expired"] and
            (art["name"],art["id"],art["digest"],art["size_in_bytes"],art["created_at"]) ==
            (primary,pin["id"],"sha256:"+pin["sha256"],pin["size"],pin["created"]), "unrelated receiver or artifact")
    measure=[s for s in job["steps"] if s["name"]=="Measure installed Office on a dedicated Linux receiver"]
    upload=[s for s in job["steps"] if s["name"]=="Retain Chromium measurements, stable screenshots and installed generation identity"]
    require(len(measure)==len(upload)==1 and measure[0]["conclusion"]=="failure" and upload[0]["conclusion"]=="success" and
            job["started_at"]<=measure[0]["started_at"]<measure[0]["completed_at"]<=upload[0]["started_at"]<=
            art["created_at"]<=upload[0]["completed_at"]<=job["completed_at"], "primary outside its upload window")
    for path,blob in plan["reviewedGitBlobs"].items():
        require(git("rev-parse",plan["source"]+":"+path)==blob, "unreviewed measurement source: "+path)
    frozen=work/"frozen/dossier"
    require(object_record(frozen/"manifest.json",plan["frozenManifest"]) ==
            {"format":"sobol.release-dossier/v1","receipts":[],"subject":plan["subject"]},"different frozen manifest")
    subject=object_record(frozen/"subject.json",plan["subject"]); inp=subject["inputs"]
    require(subject["profile"]==H2_PROFILE and object_record(frozen/"objects"/inp["migrationScope"],inp["migrationScope"])["source"]==
            plan["source"],"wrong frozen source")
    runtime,worker=validate_h2_delivery(frozen,inp)
    archive=work/(primary+".zip")
    require(archive.stat().st_size==pin["size"] and sha(archive.read_bytes())==pin["sha256"],"wrong original ZIP")
    names={n+".png" for n in SHOTS}|{"office-installed-receipt.json","office-profile.json","office-seed.json",
                                    "office-heap-progress.json","office-visual-dossier.json"}
    members=read_zip(archive,names)
    def get(n): return json.loads(members[n+".json"])
    receipt,report,heap,seed,dossier=map(get,("office-installed-receipt","office-profile","office-heap-progress","office-seed","office-visual-dossier"))
    require(receipt["schemaVersion"]=="sobol.office-browser-installed.v1" and receipt["mode"]=="visual" and receipt["qualified"] is False
            and receipt["runtimeSha256"]==runtime["tarSha256"] and receipt["generation"]==runtime["generation"] and
            receipt["reportSha256"]==sha(members["office-profile.json"]) and dossier["installedGenerations"]==
            [{"runtimeSha256":runtime["tarSha256"],"generation":runtime["generation"],
              "evidenceSha256":sha(members["office-installed-receipt.json"])}],"unbound installed evidence")
    console=[]
    for line in (work/"receiver.log").read_text(errors="replace").splitlines():
        p=line.find('{"profile":"sobol.office-browser-profile.v1"')
        if p>=0:console.append(json.JSONDecoder().raw_decode(line[p:])[0])
    require(len(console)==1 and all(console[0][k]==report[k] for k in
            ("hardware","checks","shots","keyboardToPaintMs","interactiveDrawFps","bootReplyBytes","maxOfficeFrameBytes","heapAtStart"))
            and console[0]["soakGrowthMiB"]==report["soak"]["delta15to120MiB"],"receiver log differs from bound primary")
    measured=inspect(report,heap,seed,receipt,dossier,members)
    bad=[("truncated-soak",lambda r,h,s,x,d,m:h["samples"].pop()),
         ("changed-png",lambda r,h,s,x,d,m:m.update({"L1-table.png":m["L1-graph.png"]})),
         ("omitted-worker",lambda r,h,s,x,d,m:s["workers"].pop()),
         ("wrong-animation-count",lambda r,h,s,x,d,m:r["keyboardToPaintMs"].update(count=39)),
         ("refresh-substitution",lambda r,h,s,x,d,m:r.update(interactiveDrawFps=r["refreshFps"])),
         ("disabled-mobile-probe",lambda r,h,s,x,d,m:r["mobile"].update(canonicalRows=0))]
    for label,mutate in bad:
        args=copy.deepcopy((report,heap,seed,receipt,dossier,members));mutate(*args)
        try:inspect(*args)
        except (ValueError,TypeError,KeyError,AssertionError):continue
        raise ValueError("negative control accepted: "+label)
    return {"format":"sobol.h2.visual-performance-observation.v1","source":plan["source"],"subject":plan["subject"],
            "verifier":git("rev-parse","HEAD"),"criterion":CASE,"outcome":"fail","nativeRuntime":runtime["tarSha256"],
            "generation":runtime["generation"],"worker":worker["archiveSha256"],"run":run["id"],"attempt":job["run_attempt"],
            "job":job["id"],"archive":art["id"],"zipSha256":pin["sha256"],"uploadWindow":[upload[0]["started_at"],upload[0]["completed_at"]],
            "members":{n:sha(b) for n,b in sorted(members.items())},"sourceBlobs":plan["reviewedGitBlobs"],
            "negativeControls":[x[0] for x in bad],"measurements":measured}

if __name__=="__main__":
    p=Path(sys.argv[1]);plan=json.loads((HERE/"campaign.json").read_bytes());out=Path(sys.argv[2]);out.mkdir()
    w=witness(plan,p);(out/"visual-observation.json").write_bytes(canonical(w))
    print(json.dumps({"criterion":CASE,"outcome":w["outcome"],"job":w["job"],"fps":w["measurements"]["interactiveFps"],
                      "soakMinutes":w["measurements"]["minutes"],"negativeControls":len(w["negativeControls"])}))
