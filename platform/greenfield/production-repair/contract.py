"""Frozen contract for the shared tally interaction and the controlled repair trial."""
import hashlib
import json

BRIEF = "Repair the shared tally. Every real canvas click must add one hit. Two clients must see the same total and retain their identities and both hits after a Node restart."
PLAN = {"steps": [
    {"text": "Reproduce the reported click defect", "verify": "Inspect the independent report, page and source"},
    {"text": "Repair the increment", "verify": "Freeze the result and replay both clients after restart"},
]}
CRITERIA = {"id": "shared-tally.two-clients.v1", "players": [1, 2], "clickTotals": [1, 2],
            "afterRestart": [2, 2], "identity": "distinct and stable", "shared": "visible to both"}
READ_REPORT = "cat /state/sobol-feedback.json"
READ_SOURCE = "cat app.mjs"
REPAIR = "sed -i 's/) + 2;/) + 1;/' app.mjs"
PORT = 41073
URL = f"http://127.0.0.1:{PORT}/"
PLAN_DIGEST = hashlib.sha256(json.dumps(PLAN, separators=(",", ":")).encode()).hexdigest()
