"""Render a verified Handoff 2 assessment and its pinned inputs as GitHub Markdown."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path


DIMENSIONS = {
    "positive": "Позитивная проверка",
    "invalid-command": "Невалидная команда",
    "replay-fork": "Replay / fork",
    "concurrency": "Конкуренция",
    "crash-restart": "Сбой / перезапуск",
    "external": "Внешнее наблюдение",
    "targeted-mutation": "Мутация",
}
OUTCOMES = {"pass": "PASS", "fail": "FAIL", "not_run": "NOT_RUN", "missing": "Без квитанции"}


def pinned(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"{path.name} differs from its pinned digest")
    return json.loads(data)


def demand(condition, message):
    if not condition:
        raise ValueError(message)


def table_row(values):
    return "| " + " | ".join(str(value).replace("|", r"\|").replace("\n", " ") for value in values) + " |"


def render(assessment, registry, manifest, trust, receipts):
    profile = assessment["profile"]
    ids = registry["profiles"][profile]
    found = assessment["verified"]
    missing = set(assessment["missing"])
    demand(len(missing) == len(assessment["missing"]) and not (set(found) & missing), "duplicate criterion")
    demand(len(ids) == len(set(ids)) == assessment["required"] and set(ids) == set(found) | missing, "incomplete profile")
    demand(manifest["subject"] == assessment["subject"], "different subject")
    hashes = [entry["receipt"] for entry in found.values()]
    demand(len(hashes) == len(set(hashes)) and sorted(hashes) == sorted(manifest["receipts"]), "different receipt manifest")
    for criterion, entry in found.items():
        data = pinned(receipts / entry["receipt"], entry["receipt"])["body"]
        demand(data["criterion"] == criterion and data["outcome"] == entry["outcome"]
               and data["subject"] == assessment["subject"], "different receipt")
        demand(criterion in trust["reviewers"][data["signer"]]["criteria"], "unassigned reviewer")
    counts = Counter(entry["outcome"] for entry in found.values())
    counts["missing"] = len(missing)
    demand(set(counts) <= OUTCOMES.keys(), "unknown outcome")
    coverage = assessment["invariantCoverage"]
    cells = coverage["cells"]
    demand(len(cells) * len(DIMENSIONS) == coverage["required"], "different invariant geometry")
    missing_cells = {(r["invariant"], r["dimension"]) for r in coverage["missing"]}
    observed_cells = 0
    invariant_table = [table_row(["Инвариант", *DIMENSIONS.values()]), table_row(["---"] * (len(DIMENSIONS) + 1))]
    for invariant, dimensions in sorted(cells.items()):
        demand(set(dimensions) == set(DIMENSIONS), "different evidence dimensions")
        row = [invariant]
        for dimension in DIMENSIONS:
            records = dimensions[dimension]
            demand(bool(records) == ((invariant, dimension) not in missing_cells), "inconsistent coverage")
            for record in records:
                criterion = record["criterion"]
                demand(record["invariant"] == invariant and record["dimension"] == dimension
                       and found[criterion]["receipt"] == record["receipt"], "different invariant evidence")
            observed_cells += bool(records)
            row.append(", ".join(sorted({record["criterion"] for record in records})) or "—")
        invariant_table.append(table_row(row))
    demand(observed_cells + len(missing_cells) == coverage["required"], "duplicate or unknown missing cell")
    lines = ["# Приёмка Handoff 2", "", f"**{assessment['decision'].upper()}** · {profile} · "
             + " · ".join(f"{counts[k]} {OUTCOMES[k]}" for k in ("pass", "fail", "not_run"))
             + f" · {counts['missing']} без квитанций"
             + f" · {observed_cells}/{coverage['required']} ячеек инвариантов.", "",
             f"Предмет поставки `{assessment['subject']}`. Оценённый manifest `{assessment['manifest']}`.", "",
             "Штатный оценщик проверил подписи. В таблицах приведены его результаты и SHA-256 исходных квитанций. "
             "[Оценка](assessment.json) · [Manifest](manifest.json) · [Полномочия приёмщиков](engineering-trust.json)", "",
             "## Инварианты", "",
             "В заполненной ячейке указан критерий, из квитанции которого оценщик принял наблюдение. "
             "Знак «—» означает, что для этого сочетания инварианта и вида проверки свидетельство отсутствует.", "",
             *invariant_table, "", f"## Все {len(ids)} критериев", "",
             table_row(["Критерий", "Результат", "Требование из реестра", "SHA-256 квитанции"]),
             table_row(["---"] * 4)]
    for criterion in ids:
        result = found.get(criterion)
        lines.append(table_row([criterion, OUTCOMES[result["outcome"]] if result else OUTCOMES["missing"],
                                registry["criteria"][criterion], f"`{result['receipt']}`" if result else "—"]))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("assessment", "registry", "manifest", "trust", "receipts", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--assessment-sha256", required=True)
    args = parser.parse_args()
    a = pinned(args.assessment, args.assessment_sha256)
    args.output.write_text(render(a, pinned(args.registry, a["registry"]), pinned(args.manifest, a["manifest"]),
                                  pinned(args.trust, a["trust"]), args.receipts), encoding="utf-8")
