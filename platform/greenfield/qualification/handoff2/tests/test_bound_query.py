"""Run the selected stock Code Mode program with controlled native return values."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scoped_office_call import bound_read_denial, choose_scoped


REQUEST = {"tools": [{"function": {"name": "execute"}}]}
PAYLOAD = {"scope": {"organizationId": "o", "branchId": "b", "rootId": "w"},
           "args": {"entityId": "w"}, "readPoint": {"mode": "live"}}
QUERY = {"readPoint": {"branchId": "b"}, "coverage": {"complete": True},
         "data": {"entity": {"id": "w", "title": "protected"}}}
DRIVER = r"""
const fs = require("node:fs");
const {program, rows, payload} = JSON.parse(fs.readFileSync(0, "utf8"));
const run = Object.getPrototypeOf(async () => {}).constructor("search", "tools", program);
(async () => {
  const values = [];
  for (const row of rows) {
    let calls = 0;
    async function read(input) {
      calls++;
      if (JSON.stringify(input) !== JSON.stringify(payload)) throw Error("changed input");
      if (row.throws) {
        const error = Error(row.throws);
        if (row.extra) error.data = row.extra;
        throw error;
      }
      return row.value;
    }
    const group = "t3-code-ordinary";
    const path = 'tools["' + group + '"].sobol_entity_get';
    const search = async () => ({items: (row.ambiguous ? [path, path] : [path]).map(path => ({path}))});
    try {
      values.push({value: await run(search, {[group]: {sobol_entity_get: read}}), calls});
    } catch (error) {
      values.push({failure: error.message, calls});
    }
  }
  process.stdout.write(JSON.stringify(values));
})().catch(() => { process.exitCode = 1; });
"""


def evaluate(rows, *, bound=True):
    selected = choose_scoped(REQUEST, "entity.get", "sobol_entity_get", PAYLOAD,
                             mutation=False, bound_read=bound)
    args = {"program": selected["arguments"]["code"], "rows": rows, "payload": PAYLOAD}
    result = subprocess.run(["node", "-e", DRIVER], input=json.dumps(args, sort_keys=True),
                            capture_output=True, text=True, check=True, timeout=30)
    return json.loads(result.stdout)


class BoundRead(unittest.TestCase):
    def test_allowed_and_revoked(self):
        for code in ("FORBIDDEN", "BINDING_STALE"):
            rpc = {"code": -32602, "message": code}
            carrier = {"content": [{"type": "text", "text": json.dumps(rpc)}],
                       "structuredContent": rpc, "isError": True}
            denial = {"schema": "sobol.h2.bound-query-refusal.v1", "code": code}
            rows = [{"value": QUERY}, {"value": rpc}, {"value": carrier},
                    {"throws": "MCP error -32602: " + code}]
            results = evaluate(rows)
            self.assertEqual(results, [{"value": v, "calls": 1} for v in [QUERY, denial, denial, denial]])
            self.assertEqual(bound_read_denial([{"type": "text", "text": json.dumps(denial)}]), code)
            self.assertEqual(evaluate(rows[:2], bound=False),
                             [{"value": QUERY, "calls": 1}, {"failure": "No native application result", "calls": 1}])

    def test_ambiguous_or_data_bearing_failure(self):
        rpc = {"code": -32602, "message": "FORBIDDEN"}
        rows = [{"value": {"error": rpc, "title": "protected"}},
                {"value": {"code": -32602, "message": "FORBIDDEN", "data": {"originId": "other"}}},
                {"value": {"content": [{"type": "text", "text": "BINDING_STALE"}],
                           "structuredContent": rpc, "isError": True}},
                {"value": {"code": -32603, "message": "FORBIDDEN"}},
                {"value": "diagnostic mentions FORBIDDEN"},
                {"throws": "FORBIDDEN", "extra": {"title": "protected"}},
                {"value": None}]
        for result in evaluate(rows):
            self.assertEqual(result["calls"], 1)
            self.assertIn(result["failure"], ("Unclassified native Office read result",
                                             "Unclassified native Office read failure"))
        self.assertEqual(evaluate([{"ambiguous": True, "value": rpc}]),
                         [{"failure": "Ambiguous or missing native Office method", "calls": 0}])
        # A full unexpected query after revocation still reaches the observer and fails its withdrawal check.
        mixed = evaluate([{"value": {"error": rpc, "query": QUERY}}])[0]["value"]
        self.assertEqual(mixed, QUERY)
        self.assertIsNone(bound_read_denial(mixed))
        for value in ("FORBIDDEN", {"schema": "sobol.h2.bound-query-refusal.v1", "code": "OTHER"},
                      {"schema": "sobol.h2.bound-query-refusal.v1", "code": "FORBIDDEN", "data": {}}):
            self.assertIsNone(bound_read_denial(value))
        with self.assertRaises(ValueError):
            choose_scoped(REQUEST, "entity.get", "sobol_entity_get", PAYLOAD, mutation=True, bound_read=True)
