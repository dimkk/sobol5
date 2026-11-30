import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import grader
import open_weight


class SourceReplayChecks(unittest.TestCase):
    def test_measured_output_obeys_pinned_profile_and_physical_request(self):
        mode = "scoped-line-cas-v1"
        profile = open_weight.generation_profile(mode)
        self.assertEqual(profile["outputTokens"], 1536)
        self.assertEqual(open_weight.wire_output_limit({}, 1536), 1536)
        self.assertEqual(open_weight.wire_output_limit({"max_tokens": 600}, 1536), 600)
        for body in ({"max_tokens": 1537}, {"max_completion_tokens": -1}, {"n_predict": -1},
                     {"n": True}, {"max_tokens": 600, "max_completion_tokens": 600}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                open_weight.wire_output_limit(body, 1536)
        open_weight.check_usage(mode, profile, [("settled", 6500, 1120)], [1536])
        open_weight.check_usage(mode, profile, [("unknown", None, None)], [600])
        for observed, limits in ((1400, [600]), (1537, [1536]), (100, [1537]), (100, [])):
            with self.subTest(observed=observed, limits=limits), self.assertRaises(ValueError):
                open_weight.check_usage(mode, profile, [("settled", 6500, observed)], limits)
        with self.assertRaises(ValueError):
            open_weight.check_usage(mode, None, [], None, legacy=True)
        open_weight.check_usage("finite-grant-v1", None, [("settled", 6500, 512)], None, legacy=True)
        with self.assertRaises(ValueError):
            open_weight.check_usage("finite-grant-v1", None, [("settled", 6500, 513)], None, legacy=True)

    def test_replays_first_line_bom_indentation_and_crlf_and_rejects_extra_change(self):
        old = "const wide = 'λ';"
        new = "const wide = state.next + '雪';"
        src = "\ufeff  " + old + "\t\r\nexport { wide };\r\n"
        result = src.replace(old, new)
        sha = lambda data: hashlib.sha256(data.encode()).hexdigest()
        base = sha(src)
        action = sha(
            json.dumps(["replaceLine", "app.mjs", base, old, new], ensure_ascii=False, separators=(",", ":"))
        )
        info = {
            "editMode": "scoped-line-cas-v1",
            "appliedActionDigest": action,
            "scopedEdit": {
                "source": base,
                "grant": "@sobol/replaceLine/v1/app.mjs/" + base + "/" + sha(old),
                "action": action,
                "oldLine": old,
                "newLine": new,
            },
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            seed = root / "seed"
            seed.mkdir()

            def freeze(text):
                (seed / "app.mjs").write_bytes(text.encode())
                return grader.freeze.freeze_closed(seed, root / "store")

            manifest = {"before": freeze(src), "after": freeze(result)}
            open_weight.verify_scoped_source(root, manifest, {"inference": info})
            manifest["after"] = freeze(result.replace("export", "// export"))
            with self.assertRaisesRegex(ValueError, "frozen result"):
                open_weight.verify_scoped_source(root, manifest, {"inference": info})
