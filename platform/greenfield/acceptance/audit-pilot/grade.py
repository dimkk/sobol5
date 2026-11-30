"""Independent, offline examination of the frozen synthetic two-document product."""
import argparse
import base64
import csv
import hashlib
import io
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import freeze

NS = "{http://www.w3.org/1999/xhtml}"
SUBJECT, PERIOD = "Exhibit North", "2026-11"
FIELDS = ("subject period placement ordered declared confirmed source_sha256 "
          "order_locator claim_locator confirmed_locator").split()
HASH = re.compile(r"[a-f0-9]{64}")


def checked_doc(data):
    if len(data) > 256_000 or b"<!" in data or b"<?" in data:
        raise ValueError("unsupported document size or declaration")
    return ET.fromstring(data)


def frozen(store, digest):
    if not HASH.fullmatch(digest):
        raise ValueError("invalid artifact reference")
    data = (store / (digest + ".json")).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("frozen bytes do not match expected artifact")
    snap = json.loads(data)
    if snap["format"] != "sobol.snapshot.v1" or set(snap["entries"]) != {"annex.csv", "conclusion.xhtml"}:
        raise ValueError("expected the frozen conclusion and annex")
    output = {}
    for name, record in snap["entries"].items():
        if record["type"] != "file" or record["executable"]:
            raise ValueError("expected non-executable report files")
        output[name] = base64.b64decode(record["base64"], validate=True)
    return output


def evaluate(store, artifact):
    product = frozen(store, artifact)
    source = (HERE / "source" / "evidence.xhtml").read_bytes()
    source_hash = freeze.sha(source)
    source_rows = {}
    for tr in checked_doc(source).findall(f".//{NS}tbody/{NS}tr"):
        rid, subject, period, location, kind, units = [td.text for td in tr.findall(NS+"td")]
        if tr.get("id") != rid or rid in source_rows:
            raise ValueError("ambiguous source locator")
        source_rows[rid] = (subject, period, location, kind, int(units))
    scoped = [v for v in source_rows.values() if v[:2] == (SUBJECT, PERIOD)]
    ordered = {v[2]: v[4] for v in scoped if v[3] == "order"}
    totals = {kind: sum(v[4] for v in scoped if v[3] == kind) for kind in ("order", "claim", "signed")}
    confirmed = {v[2]: v[4] for v in scoped if v[3] == "signed"}
    gaps = [(k, qty - confirmed.get(k, 0)) for k, qty in ordered.items() if qty > confirmed.get(k, 0)]
    if len(gaps) != 1 or not totals["order"]:
        raise ValueError("unsupported pilot population")
    findings = []
    def check(test, ident, locator):
        findings.append({"criterion": ident, "locator": locator, "passed": bool(test)})
    try:
        reader = csv.DictReader(io.StringIO(product["annex.csv"].decode(), newline=""), strict=True)
        if reader.fieldnames != FIELDS:
            raise ValueError("annex headings")
        annex = list(reader)
        ids = [r.get("placement") or "" for r in annex]
        check(sorted(ids) == sorted(ordered), "population", "annex.csv")
        for index, row in enumerate(annex, start=2):
            prefix = f"annex.csv:row{index}"
            complete = set(row) == set(FIELDS) and all(isinstance(v,str) for v in row.values())
            check(complete, "complete-annex-row", prefix)
            if not complete:
                continue
            check((row["subject"],row["period"]) == (SUBJECT,PERIOD), "case-period", prefix)
            check(row["source_sha256"] == source_hash, "source-version", prefix)
            for col, kind, key in (("ordered","order","order_locator"),("declared","claim","claim_locator"),("confirmed","signed","confirmed_locator")):
                locator = row[key]
                filename, separator, rid = locator.partition("#")
                observed = source_rows.get(rid)
                valid = bool(separator) and filename == "evidence.xhtml" and observed is not None
                check(valid and observed[:4] == (SUBJECT,PERIOD,row["placement"],kind)
                      and row[col] == str(observed[4]), "evidence-"+kind, prefix+"/"+col)
        conclusion = checked_doc(product["conclusion.xhtml"])
        allowed = {"html":{"lang"},"head":set(),"title":set(),"body":set(),"h1":set(),
                   "p":{"id"},"span":{"id"},"a":{"href"}}
        visible = conclusion.tag == NS+"html" and all(el.tag.startswith(NS) and el.tag[len(NS):] in allowed
            and set(el.attrib) <= allowed[el.tag[len(NS):]] for el in conclusion.iter())
        check(visible, "visible-deliverable", "conclusion.xhtml")
        indexed = [el for el in conclusion.iter() if el.get("id")]
        values = {el.get("id"): (el.text or "").strip() for el in indexed}
        check(len(indexed) == len(values), "unique-summary-addresses", "conclusion.xhtml")
        wanted = {"subject": SUBJECT, "period": PERIOD, "ordered": str(totals["order"]),
                  "declared": str(totals["claim"]), "confirmed": str(totals["signed"]),
                  "percentage": f"{100*totals['signed']/totals['order']:.0f}%",
                  "gap-placement": gaps[0][0], "gap-units": str(gaps[0][1])}
        body = conclusion.find(NS+"body")
        def normalized(value):
            return " ".join(value.split())
        summary = [normalized("".join(el.itertext())) for el in body] if body is not None else []
        permitted = [
            f"Coverage review for {SUBJECT}",
            f"Reporting period {PERIOD}.",
            f"The provider declared {wanted['declared']} units against {wanted['ordered']} ordered. Signed records confirm {wanted['confirmed']} units, or {wanted['percentage']} of the order.",
            f"{wanted['gap-placement']} has {wanted['gap-units']} unit still unsupported by signed evidence. Request a signed record for the outstanding unit.",
            "Evidence and calculations by placement",
        ]
        # Only the finite, independently rendered statement profile has an automated verdict.
        # Unrecognised narrative requires a competent reviewer before it can be accepted.
        gap_text = [permitted[3], f"Signed evidence is missing for {wanted['gap-units']} unit at {wanted['gap-placement']}. Request supporting documentation."]
        semantic = len(summary)==len(permitted) and summary[:3]==permitted[:3] and summary[3] in gap_text and summary[4:]==permitted[4:]
        orphan_text = body is None or bool((body.text or "").strip()) or any((el.tail or "").strip() for el in body)
        check(semantic and not orphan_text, "supported-visible-assertions", "conclusion.xhtml#open")
        for key,value in wanted.items():
            check(values.get(key) == value, "summary-"+key, "conclusion.xhtml#"+key)
        anchors=list(conclusion.iter(NS+"a"))
        sections=[el.tag for el in conclusion]
        shape=(sections==[NS+"head",NS+"body"] and [el.tag for el in conclusion[0]]==[NS+"title"]
               and body is not None and [el.tag for el in body]==[NS+"h1",NS+"p",NS+"p",NS+"p",NS+"p"])
        if shape:
            shape = (not list(conclusion[0][0]) and not any((x.text or "").strip() for x in [conclusion,conclusion[0],body])
                     and not any((x.tail or "").strip() for x in [*conclusion,*conclusion[0],*body])
                     and all(child.tag == NS+"span" and not list(child) for section in list(body)[:4] for child in section)
                     and all(child.tag == NS+"a" and not list(child) for child in body[-1]))
        check(shape, "visible-sections", "conclusion.xhtml")
        usable=(shape and len(anchors)==1 and list(body[-1])==anchors and anchors[0].get("href")=="annex.csv"
                and normalized("".join(anchors[0].itertext()))==permitted[-1])
        check(usable, "annex-link", "conclusion.xhtml")
    except (ET.ParseError, csv.Error, UnicodeError, TypeError, KeyError, ValueError) as e:
        findings.append({"criterion":"readable-pair","locator":type(e).__name__,"passed":False})
    return {"schema":"sobol.x1.synthetic-pilot/v1","artifact":artifact,"evidenceSha256":source_hash,
            "criteriaSha256":freeze.sha((HERE/"criteria.json").read_bytes()),"checks":findings,
            "decision":"fixture_pass" if all(x["passed"] for x in findings) else "repair",
            "businessAcceptance":"not_assessed"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store",type=Path)
    parser.add_argument("artifact",help="SHA-256 captured by acceptance/freeze.py")
    args=parser.parse_args()
    try:
        result=evaluate(args.store,args.artifact)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        sys.exit(0 if result["decision"] == "fixture_pass" else 1)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(2,str(error)+"\n")
