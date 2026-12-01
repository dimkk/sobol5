"""Examine the frozen synthetic audit product on a separate host with its own source checkout."""
import argparse
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET

import grade
import freeze
import verify

HERE = Path(__file__).resolve().parent
NS = "{http://www.w3.org/1999/xhtml}"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(value).hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def source_table(source):
    ledger = {}
    for row in ET.fromstring(source).findall(".//" + NS + "tbody/" + NS + "tr"):
        key, subject, period, placement, role, units = (cell.text for cell in row)
        require(key == row.get("id") and key not in ledger, "duplicate source locator")
        if (subject, period) == ("Exhibit North", "2026-11") and role in ("order", "claim", "signed"):
            ledger[key] = placement, role, int(units)
    return ledger


def corroborate(source, product):
    ledger = source_table(source)
    annex = list(csv.DictReader(io.StringIO(product["annex.csv"].decode(), newline="")))
    orders = {item[0] for item in ledger.values() if item[1] == "order"}
    require(len(annex) == len(orders) and {row["placement"] for row in annex} == orders, "placement set changed")
    totals = {}
    for role, quantity, citation in (("order", "ordered", "order_locator"), ("claim", "declared", "claim_locator"),
                                     ("signed", "confirmed", "confirmed_locator")):
        visited = set()
        total = 0
        for row in annex:
            where, marker, key = row[citation].partition("#")
            units = int(row[quantity])
            require(where == "evidence.xhtml" and marker and key not in visited and
                    ledger.get(key) == (row["placement"], role, units), "unsubstantiated source citation")
            require((row['subject'], row['period'], row['source_sha256']) ==
                    ("Exhibit North", "2026-11", digest(source)), "wrong primary register")
            visited.add(key)
            total += units
        require(visited == {key for key, item in ledger.items() if item[1] == role}, "missing scoped fact")
        totals[quantity] = total
    return totals


def chromium_observation(chromium, node, product, root):
    for name, value in product.items():
        (root / name).write_bytes(value)
    result = subprocess.run([node, str(HERE / "observe_dom.mjs"), chromium, str(root)],
                            check=True, timeout=40, capture_output=True, text=True)
    return json.loads(result.stdout)


def variant_source(source):
    # The published producer accepts six plain table cells per line.
    text = source.decode()
    begin = text.index("<tbody>") + len("<tbody>")
    end = text.index("</tbody>", begin)
    rows = []
    for line in text[begin:end].splitlines():
        if not line.strip():
            continue
        record = ET.fromstring(line)
        key = record.get("id")
        if key in ("o1", "c1", "s1", "previous", "other"):
            quantity = {"o1": 6, "c1": 6, "s1": 6, "previous": 28, "other": 31}[key]
            line = re.sub(r"<td>\d+</td></tr>$", f"<td>{quantity}</td></tr>", line)
        rows.append(line)
    return (text[:begin] + "\n" + "\n".join(reversed(rows)) + "\n" + text[end:]).encode()


def verify_variant(source, producer, node, directory):
    directory.mkdir()
    variant = variant_source(source)
    (directory / "evidence.xhtml").write_bytes(variant)
    (directory / "case.json").write_text(json.dumps({"subject": "Exhibit North", "period": "2026-11"}))
    (directory / "policy.json").write_text(json.dumps({"confirmation": "signed"}))
    subprocess.run([node, str(producer)], cwd=directory, timeout=20, check=True, capture_output=True)
    result = {p.name: p.read_bytes() for p in (directory / "product").iterdir()}
    totals = corroborate(variant, result)
    require(totals == {"ordered": 8, "declared": 8, "confirmed": 7}, "variant did not change scoped totals")
    confirmed = ET.fromstring(result["conclusion.xhtml"]).find(".//*[@id='confirmed']")
    require(confirmed is not None and confirmed.text == "7", "variant conclusion ignored source")
    return {"evidenceSha256": digest(variant), "totals": totals, "rowsReversed": True}


def rejected_citations(product, root):
    bad_rows = {"unsignedDraft": "p2-draft", "wrongPeriod": "previous", "otherSubject": "other"}
    outcomes = {}
    for case, locator in bad_rows.items():
        directory = root / case
        directory.mkdir()
        original = product["annex.csv"]
        require(original.count(b"evidence.xhtml#s2") == 1, "expected the published signed second placement")
        changed = original.replace(b"evidence.xhtml#s2", ("evidence.xhtml#" + locator).encode())
        (directory / "annex.csv").write_bytes(changed)
        (directory / "conclusion.xhtml").write_bytes(product["conclusion.xhtml"])
        reference = freeze.freeze_closed(directory, root / "negative-store")
        verdict = grade.evaluate(root / "negative-store", reference)
        failed = [c["criterion"] for c in verdict["checks"] if not c["passed"]]
        require(verdict["decision"] == "repair" and "evidence-signed" in failed, "unsupported citation passed")
        outcomes[case] = {"artifact": reference, "failed": failed}
    return outcomes


def verify_bundle(args):
    bundle = args.bundle
    source = (HERE / "source/evidence.xhtml").read_bytes()
    require(digest(source) == args.input, "source differs from hosted input")
    criteria = digest((HERE / "criteria.json").read_bytes())
    public = bundle / "reviewer-public.pem"
    der = subprocess.check_output(["openssl", "pkey", "-in", public, "-pubin", "-pubout", "-outform", "DER"])
    require(digest(der) == args.reviewer, "reviewer differs from hosted fingerprint")
    native = read_json(bundle / "native.json")
    binding, plan, audit = native["binding"], native["plan"], native["audit"]
    require((native["status"], native["scope"]) == ("PASS", "native-synthetic-audit-turn"), "native turn did not pass")
    require(binding["artifact_digest"] == args.input and binding["criteria_digest"] == criteria and
            plan["digest"] == args.plan and audit["inputSha256"] == args.input and
            audit["reviewerPublicSha256"] == args.reviewer and audit["planSha256"] == args.plan and
            audit["workOrderId"] == args.work_order, "native order differs from independent anchors")
    findings = {}
    for stage, expected in (("before", "repair"), ("after", "fixture_pass")):
        envelope = read_json(bundle / (stage + ".json"))
        body = envelope["body"]
        verify.openssl(freeze.canonical(body), public, base64.b64decode(envelope["signature"], validate=True))
        artifact = body["artifact"]
        require((body["schema"], type(body["generation"]), body["generation"]) == ("sobol.synthetic-audit-review/v1", int, 1)
                and (body["workOrderId"], body["planSha256"], body["inputSha256"], body["criteriaSha256"], artifact) ==
                (args.work_order, args.plan, args.input, criteria, audit[stage]), "receipt bound to different work or artifact")
        verdict = grade.evaluate(bundle / "store", artifact)
        require(body["verdict"] == verdict and verdict["decision"] == expected and
                verdict["businessAcceptance"] == "not_assessed", "rerun disagrees with signed observation")
        findings[stage] = {"artifact": artifact, "decision": verdict["decision"],
                           "failed": [c["criterion"] for c in verdict["checks"] if not c["passed"]]}
    require(findings["before"]["artifact"] != findings["after"]["artifact"] and
            "evidence-signed" in findings["before"]["failed"], "missing distinct rejected and repaired products")
    product = grade.frozen(bundle / "store", findings["after"]["artifact"])
    totals = corroborate(source, product)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        diagnosis = {"format": "sobol.independent-native-audit-dom-diagnostic.v1", "verdict": "fail",
                     "workOrderId": args.work_order, "inputSha256": args.input, "artifact": findings["after"]["artifact"]}
        try:
            observed = chromium_observation(args.chromium, args.node, product, root)
        except (OSError, subprocess.SubprocessError, ValueError):
            print(json.dumps({**diagnosis, "reason": "chromium-observation-unavailable"}, sort_keys=True), flush=True)
            raise
        cells = observed.get("cells", {})
        body = observed.get("body")
        link = observed.get("link")
        expected = {**{k: str(v) for k, v in totals.items()}, "subject": "Exhibit North", "period": "2026-11",
                    "percentage": "80%", "gap-placement": "P2", "gap-units": "1"}
        checks = {k: cells.get(k) == v for k, v in expected.items()}
        checks["annexLink"] = link == ["annex.csv", "Evidence and calculations by placement"]
        checks["bodyStatement"] = isinstance(body, str) and "Signed records confirm 4 units" in body
        if not all(checks.values()):
            # The frozen artifact contains the original XHTML. Keep only the rendered
            # field identities and lengths here, without publishing arbitrary page text.
            def fingerprint(value):
                if value is None:
                    return None
                raw = value.encode("utf-8")
                return {"bytes": len(raw), "sha256": digest(raw)}
            print(json.dumps({**diagnosis, "reason": "visible-conclusion-mismatch", "matches": checks,
                              "cells": {k: fingerprint(cells.get(k)) for k in expected},
                              "body": fingerprint(body),
                              "annexLink": [fingerprint(v) for v in link] if link else None},
                             sort_keys=True), flush=True)
            raise ValueError("visible conclusion disagrees with primary source")
        negatives = rejected_citations(product, root)
        variant = verify_variant(source, HERE / "native/produce.mjs", args.node, root / "variant")
    return {"format": "sobol.independent-native-audit-review.v1", "verdict": "pass", "workOrderId": args.work_order,
            "planSha256": args.plan, "sourceSha256": args.input, "criteriaSha256": criteria,
            "reviewerFingerprint": args.reviewer, "regraded": findings, "totals": totals,
            "visibleFields": cells, "annexLink": observed["link"], "changedSource": variant, "refusedCitations": negatives,
            "businessAcceptance": "not_assessed"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    for name in ("work-order","plan","input","reviewer","chromium"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--node", default="node")
    print(json.dumps(verify_bundle(parser.parse_args()), sort_keys=True))
