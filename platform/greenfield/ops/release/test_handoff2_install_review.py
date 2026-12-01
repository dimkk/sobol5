import copy
import unittest
from review_handoff2_install import check_install, check_startup_failure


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

    def test_premature_process_exit_requires_same_installation_and_restored_worker(self):
        runtime = {"tarSha256": "a" * 64, "tarBytes": 132, "generation": "b" * 64, "extractorSha256": "c" * 64}
        worker = {"archiveSha256": "d" * 64, "imageId": "sha256:" + "e" * 64}
        anchors = {"runtimeSha256": runtime["tarSha256"], "generation": runtime["generation"]}
        health = {**anchors, "format": "sobol.installed-native-health-failure.v1", "program": "opencode", "phase": "serve-health",
                  "errorType": "ServeError", "reason": "LISTEN_FAILED", "childStatus": 1}
        transport = {**anchors, "format": "sobol.h2.installed-delivery-controls.v1", "extractorSha256": runtime["extractorSha256"],
                     "observations": {"wrongRuntimePin": {"inputSha256": runtime["tarSha256"], "inputBytes": 132, "exitCode": 1, "published": False},
                                      "wrongManifestPin": {"inputSha256": runtime["generation"], "exitCode": 1, "reason": "untrusted runtime manifest"}}}
        store = {**anchors, **worker, "architecture": "amd64", "scope": "receiving-account-rootless-store", "receiverUid": 1002,
                 "networkInterfaces": ["lo"], "workerStarted": True, "workerRetired": True,
                 "accountDefaultStoreVerified": True, "independentRootlessChromiumDom": True}
        originals = [health, transport, store]
        self.assertEqual(list(check_startup_failure(*originals, runtime, worker).values()), [True, True, False])
        for i, key, wrong in [(0, "childStatus", True), (0, "program", "worker"), (0, "reason", "unrecorded"),
                              (1, "runtimeSha256", "wrong"), (1, "observations", {}), (2, "imageId", "wrong"),
                              (2, "receiverUid", 0), (2, "independentRootlessChromiumDom", False)]:
            with self.subTest(key=key):
                inputs = copy.deepcopy(originals)
                inputs[i][key] = wrong
                with self.assertRaises(ValueError):
                    check_startup_failure(*inputs, runtime, worker)
