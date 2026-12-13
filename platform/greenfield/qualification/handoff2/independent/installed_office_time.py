"""Exercise OF-12 using the unmodified delivered Office, native writer, and real Chromium."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from uuid import uuid4

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from installed import digest, launch
from office_mcp_scenario import administrative_token, owner_command


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def counts(database):
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        watched = sorted(t for t in tables if t in {"sobol_control_charges", "sobol_model_attempts",
                         "sobol_control_native_physical", "orchestration_v2_effect_outbox",
                         "orchestration_v2_projection_run_attempts", "sobol_control_declared_effects"})
        if not {"sobol_control_charges", "sobol_model_attempts", "orchestration_v2_effect_outbox"} <= set(watched):
            raise ValueError("native side-effect tables unavailable")
        return {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in watched}


def verify_event(event, row):
    # This ordinal-only fixture produces one native coverage event. Keep the
    # visible label, full DOM and expanded native identity independently bound.
    if (event["type"] != "coverage.changed" or event["subjectId"] is not None
            or event["sourceOccurredAt"] is not None):
        raise ValueError("unexpected ordinal event")
    text = (f'{event["commitSeq"]} Обновлены сведения о полноте данных · '
            f'Зафиксировано {event["recordedAt"]} · Время источника неизвестно')
    if (row["visible"] != text + " Реквизиты события" or row["identity"] != event["type"]
            or row["events"] != [text + "Реквизиты события" + event["type"]]):
        raise ValueError("event title, native identity or timestamp attribution changed")


def qualify(report, directory):
    native = report["native"]
    event, live = native["event"], native["live"]
    browser = report["browser"]
    if browser["status"] != "OBSERVED":
        raise ValueError(browser.get("reason", "incomplete physical observation"))
    if (report["effectsBefore"] != report["effectsAfter"] or len(browser["wire"]) != 2
            or [s["stage"] for s in browser["stages"]] != ["initial", "missing", "known"]):
        raise ValueError("read-only effects, stage or native request count changed")
    first, gap, known = browser["stages"]
    for row in browser["stages"]:
        if (row["screenshot"] != row["stage"] + ".png" or digest(directory / row["screenshot"]) != row["sha256"]
                or not (directory / row["screenshot"]).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
                or row["timeInputs"] != 1 or row["pathname"] != "/office/" + native["scope"]["organizationId"]
                or row["query"]["branch"] != native["scope"]["branchId"]):
            raise ValueError("rendered stage scope, timestamp control or PNG mismatch")
        verify_event(event, row)
    if (gap["query"] != first["query"] or gap["displayedCut"] != first["displayedCut"]
            or first["alerts"] or not any("HISTORY_TIME_UNAVAILABLE" in a for a in gap["alerts"])
            or known["alerts"] or known["query"].get("cut") != str(live["readPoint"]["commitSeq"])
            or known["displayedCut"] != str(live["readPoint"]["commitSeq"])):
        raise ValueError("typed failure or navigation to the known native cut is absent")
    for row, stamp, expected in zip(browser["wire"], (native["unobserved"], event["recordedAt"]),
                                     (native["missing"], native["known"]), strict=True):
        request = row["request"]
        if (request["operation"] != "organization.get" or request["input"]["scope"] != native["scope"]
                or request["input"]["readPoint"] != {"mode":"time", "branchId":native["scope"]["branchId"],
                                                       "recordedAt":stamp, "resolution":"at_or_before"}
                or request["input"]["args"] != {"includeInactive": True} or request["input"]["page"] != {"limit": 1}
                or row["exit"].get("_tag") != "Success" or expected.get("_tag") != "Success"):
            raise ValueError("browser request differs from independent native receiver")
        actual, reference = row["exit"]["value"], expected["value"]
        if "error" in reference:
            if actual != reference:
                raise ValueError("browser did not receive the exact native typed refusal")
        else:
            # Cursor MACs include an independent issuance time. Compare the actual
            # state and the paging semantics, retaining each original cursor.
            for field in ("readPoint", "coverage", "data"):
                if actual.get(field) != reference[field]:
                    raise ValueError("browser native time result differs on " + field)
            for field in ("returned", "hasMore"):
                if actual["page"].get(field) != reference["page"][field]:
                    raise ValueError("known cut returned different page metadata")


def run(args):
    args.output.mkdir(parents=True, exist_ok=False)
    delivery = json.loads(args.delivery.read_bytes())
    kit = json.loads((args.kit / "kit.json").read_bytes())
    if (delivery["generation"] != args.generation or kit["generation"] != args.generation
            or delivery["tarSha256"] != args.runtime_sha256 or digest(args.archive) != args.runtime_sha256):
        raise ValueError("delivered archive or generation mismatch")
    report = {"format":"sobol.installed-office-history-time.v1", "case":"OF-12", "status":"HOLD",
              "runtimeSha256":delivery["tarSha256"], "generationSha256":kit["generation"],
              "harnessSha256":digest(Path(__file__)), "browserHarnessSha256":digest(HERE / "office_time.mjs")}
    try:
        with launch(args.kit, kit["generation"], False) as (origin, secret, _, client, db, *_):
            owner = administrative_token(origin, secret, client.http)
            branch, root, child = (str(uuid4()) for _ in range(3))
            native = report["native"] = {"writes":[]}
            def commit(command):
                result = owner_command(origin, owner, client.http, command)
                native["writes"].append({"request":command,"response":result})
                return result
            commit({"op":"init","branch":branch})
            def put(key, parent, rev):
                return commit({"op":"put","branch":branch,"request":str(uuid4()),"expected":rev,
                               "entity":{"kind":"organization","key":key,"parent":parent,"links":[],"refs":[]}})
            first = put(root, None, 0)
            last = put(child, root, 1)
            if (first["at"], last["at"]) != (1,2):
                raise ValueError("native ordinal-only revisions unavailable")
            native["unobserved"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            time.sleep(.035)
            scope = native["scope"] = {"organizationId":first["id"], "branchId":branch, "rootId":None, "extent":"subtree"}
            def query(op, point, options):
                payload = {"operation":op,"input":{"scope":scope,"readPoint":point,"args":options,"page":{"limit":1}}}
                packet = {"origin":origin,"bootstrap":secret,"tag":"sobol.officeQuery","payload":payload}
                proc = subprocess.run([args.kit / "generation/bin/node", HERE.parent / "mcp_receiver_owner.mjs"],
                                      input=json.dumps(packet), text=True, capture_output=True, check=True, timeout=25)
                return json.loads(proc.stdout)
            live = native["live"] = query("organization.get", {"mode":"live"}, {"includeInactive":True})["value"]
            cut = live["readPoint"]
            history = live["coverage"]["history"]
            if (cut["branchRevision"] != 2 or history["timeMapping"] != "partial"
                    or history["ordinalOnlyThroughCommitSeq"] != cut["commitSeq"]):
                raise ValueError("native ordinal coverage missing")
            events = query("events.read", {"mode":"at","branchId":branch,"commitSeq":cut["commitSeq"]}, {"afterCommitSeq":0})
            observed = [e for e in events["value"]["data"]["events"] if e["observation"] == "native"]
            if len(observed) != 1:
                raise ValueError("ambiguous observed native event")
            event = native["event"] = observed[0]
            if (event["type"] != "coverage.changed" or event["sourceOccurredAt"] is not None
                    or event["recordedAt"] <= native["unobserved"] or event["commitSeq"] != cut["commitSeq"]):
                raise ValueError("native event timestamp or cut invented")
            for key, stamp in [("missing",native["unobserved"]), ("known",event["recordedAt"])]:
                native[key] = query("organization.get", {"mode":"time","branchId":branch,"recordedAt":stamp,
                                                        "resolution":"at_or_before"}, {"includeInactive":True})
            if (native["missing"]["value"]["error"]["code"] != "HISTORY_TIME_UNAVAILABLE"
                    or native["known"]["value"]["data"] != live["data"] or native["known"]["value"]["readPoint"] != cut):
                raise ValueError("independent native time resolution mismatch")
            report["effectsBefore"] = counts(db)
            browser_input = {"origin":origin,"bootstrap":secret,"scope":scope,"cut":cut["commitSeq"],
                             "missingTime":native["unobserved"],"recordedAt":event["recordedAt"]}
            subprocess.run([args.kit / "generation/bin/node", HERE / "office_time.mjs", args.playwright_root,
                            args.chromium, args.output], input=json.dumps(browser_input), text=True, check=True, timeout=100)
            report["effectsAfter"] = counts(db)
            report["browser"] = json.loads((args.output / "browser.json").read_bytes())
            qualify(report,args.output)
            report["status"] = "PASS"
    except Exception as exc:
        report["reason"] = str(exc)
    write(args.output / "office-time.json",report)
    print(json.dumps({k:report[k] for k in ("case","status","runtimeSha256","generationSha256","reason") if k in report}))
    return 0 if report["status"] == "PASS" else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("kit","delivery","archive","playwright-root","chromium","output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--runtime-sha256", required=True)
    parser.add_argument("--generation", required=True)
    raise SystemExit(run(parser.parse_args()))
