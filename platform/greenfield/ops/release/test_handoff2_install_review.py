import copy
import unittest
from review_handoff2_install import check_install


class InstalledReview(unittest.TestCase):
    def test_requires_observed_office_mcp_and_independently_delivered_bytes(self):
        catalog = [{"mcpName": f"example_{i}"} for i in range(36)]
        runtime = {"tarSha256": "a" * 64, "tarBytes": 120, "generation": "b" * 64}
        worker = {"archiveSha256": "c" * 64, "imageId": "sha256:" + "d" * 64}
        receipt = {
            "format": "sobol.second-linux-host-install.v1", "verdict": "pass",
            "checkoutBuilt": False, "runtimeTarBytes": 120,
            "runtime": {"tarSha256": runtime["tarSha256"], "generation": runtime["generation"]},
            "health": {"anchor": runtime["generation"], "health": {"t3Authenticated": True,
                                                                    "officeAssetDigests": {"/office": "e" * 64}}},
            "nativeOfficeMcp": {"runtimeSha256": runtime["tarSha256"], "generation": runtime["generation"],
                                "scope": "installed-office-mcp-draft-and-history",
                                "schema": "sobol.h2.installed-probe.v1", "forcedWebGlLossReachedTable": True,
                                "work": {"commitSeq": 4}, "paused": {"commitSeq": 5},
                                "catalog": [row["mcpName"] for row in catalog]},
            "worker": {**worker, "architecture": "amd64"}, "independentRootlessChromiumDom": True}
        expected = {"/office": "e" * 64}
        self.assertTrue(all(check_install(receipt, runtime, worker, catalog, expected).values()))
        for path, value in [(("nativeOfficeMcp", "generation"), "f" * 64),
                            (("nativeOfficeMcp", "catalog"), ["example_0"] * 36),
                            (("nativeOfficeMcp", "paused"), {"commitSeq": 4}),
                            (("worker", "archiveSha256"), "e" * 64),
                            (("health", "health", "officeAssetDigests"), {"/office": "wrong-bytes"}),
                            (("checkoutBuilt",), True)]:
            with self.subTest(path=path):
                changed = copy.deepcopy(receipt)
                parent = changed
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = value
                self.assertFalse(all(check_install(changed, runtime, worker, catalog, expected).values()))
