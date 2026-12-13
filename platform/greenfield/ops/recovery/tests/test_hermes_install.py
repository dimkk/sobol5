import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runtime_health as health


def synthetic_public(index):
    der = bytes.fromhex("302a300506032b6570032100") + hashlib.sha256(str(index).encode()).digest()
    return b"-----BEGIN PUBLIC KEY-----\n" + base64.b64encode(der) + b"\n-----END PUBLIC KEY-----\n"


class InstalledProviders(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state, self.gen = root / "state", root / "generation"
        self.state.mkdir(mode=0o700)
        self.hermes = self.state / "hermes"
        self.hermes.mkdir(mode=0o700)
        self.python = self.hermes / ".venv/bin/python"
        self.python.parent.mkdir(parents=True)
        self.python.symlink_to(sys.executable)
        self.shim = self.hermes / "sobol_hermes.py"
        self.profile = self.hermes / "profile.json"
        self.spec = self.hermes / "t3-provider.json"
        self.shim.write_text("# synthetic")
        self.profile.write_text(json.dumps({"model": "offline"}))
        self.config = {"driver": "acpRegistry", "displayName": "Hermes Agent", "enabled": True,
                       "usageAccess": "denied", "config": {"source": "local", "commandPath": str(self.python),
                       "commandArgs": ["-I", "-B", str(self.shim)], "customModels": ["offline"]}}
        self.write_spec()
        release = self.hermes / "release.json"
        release.write_text(json.dumps({"shim": hashlib.sha256(self.shim.read_bytes()).hexdigest(),
                                      "profile": hashlib.sha256(self.profile.read_bytes()).hexdigest()}))
        for path in (self.shim, self.profile, self.spec, release):
            path.chmod(0o600)

    def write_spec(self):
        self.spec.write_text(json.dumps({"providerInstances": {"sobol-hermes": self.config}}))

    def test_initial_provision_and_user_settings_persist(self):
        home, _, env = health.config(self.gen, self.state, engineering=False)
        settings = home / "userdata/settings.json"
        providers = json.loads(settings.read_bytes())["providerInstances"]
        self.assertEqual(set(providers), {"opencode", "sobol-hermes"})
        self.assertEqual(self.config, providers["sobol-hermes"])
        self.assertEqual(env["SOBOL_HERMES_ROOT"], str(self.hermes))
        self.assertEqual(env["SOBOL_PACER_POLICY"], str(self.state / "pacer.json"))
        providers["sobol-hermes"]["enabled"] = False
        edited = json.dumps({"providerInstances": providers})
        settings.write_text(edited)
        health.config(self.gen, self.state, engineering=False)
        self.assertEqual(settings.read_text(), edited)

    def test_standalone_engineering_fixture_never_loads_hermes(self):
        home, _, env = health.config(self.gen, self.state)
        self.assertNotIn("SOBOL_HERMES_ROOT", env)
        self.assertNotIn("SOBOL_PACER_POLICY", env)
        self.assertNotIn("sobol-hermes", (home / "userdata/settings.json").read_text())

    def test_pinned_model_available_before_first_discovery(self):
        actual = health.managed_hermes(self.hermes)
        self.assertEqual(actual["config"]["customModels"], ["offline"])
        self.config["config"]["customModels"].append("another")
        self.write_spec()
        with self.assertRaisesRegex(ValueError, "unexpected Hermes provider"):
            health.managed_hermes(self.hermes)

    def test_two_efforts_share_one_launcher_and_limits_with_distinct_pins(self):
        main = {"model": "offline", "effort": "low", "maxInput": 1000}
        self.profile.write_text(json.dumps(main))
        primary = hashlib.sha256(self.profile.read_bytes()).hexdigest()
        release = self.hermes / "release.json"
        data = json.loads(release.read_bytes())
        alternatives = [{"model": "offline", "effort": "high"}, {"model": "another", "effort": "none"}]
        data.update(profile=primary, profiles=alternatives)
        release.write_text(json.dumps(data))
        home, _, env = health.config(self.gen, self.state, engineering=False)
        self.assertEqual(env["SOBOL_HERMES_RELEASE_SHA256"], hashlib.sha256(release.read_bytes()).hexdigest())
        providers = json.loads((home / "userdata/settings.json").read_bytes())["providerInstances"]
        self.assertEqual(providers.pop("sobol-hermes"), self.config)
        self.assertEqual(providers.pop("opencode")["driver"], "opencode")
        for item in alternatives:
            pin = json.dumps([primary, item["model"], item["effort"]], separators=(",", ":")).encode()
            instance = "sobol-hermes-" + hashlib.sha256(pin).hexdigest()[:16]
            provider = providers.pop(instance)
            self.assertEqual(provider["usageAccess"], "denied")
            self.assertEqual(provider["config"], {**self.config["config"], "customModels": [item["model"]],
                "commandArgs": ["-I", "-B", str(self.shim), instance]})
        self.assertFalse(providers)
        self.assertEqual(json.loads(self.profile.read_bytes()), main)

    def test_reject_ambiguous_or_unowned_alternatives(self):
        main = {"model": "offline", "effort": "low"}
        alt = {**main, "effort": "high"}
        for profiles in ([], [main], None, [alt, alt], [{**alt, "effort": "unlimited"}],
                         [{**alt, "endpoint": "remote"}], [{**alt, "commandPath": "arbitrary"}],
                         [{**alt, "maxInput": 999999}], [{**alt, "model": "/bin/other"}],
                         [{**alt, "model": str(i)} for i in range(16)]):
            with self.subTest(profiles=profiles), self.assertRaises(ValueError):
                health.check_hermes_profiles(main, profiles)
        with self.assertRaises(ValueError):
            health.check_hermes_profiles({"model": None}, [alt])

    def test_only_explicit_feedback_mode_reaches_office(self):
        with mock.patch.dict(os.environ, {"SOBOL_FEEDBACK": "ACTIVE"}), \
                mock.patch.object(os, "execve") as execute, mock.patch.object(os, "chdir"):
            for args, expected in (({}, "FLAG_ONLY"), ({"feedback": "OFF"}, "OFF"),
                                   ({"feedback": "ACTIVE"}, "ACTIVE")):
                health.serve(self.gen, self.state, 3773, **args)
                self.assertEqual(execute.call_args.args[2]["SOBOL_FEEDBACK"], expected)
            execute.reset_mock()
            with self.assertRaisesRegex(ValueError, "invalid feedback"):
                health.serve(self.gen, self.state, 3773, feedback="all")
            execute.assert_not_called()

    def test_no_model_does_not_advertise_a_provider_route(self):
        self.profile.write_text(json.dumps({"model": None}))
        release = self.hermes / "release.json"
        data = json.loads(release.read_bytes())
        data["profile"] = hashlib.sha256(self.profile.read_bytes()).hexdigest()
        release.write_text(json.dumps(data))
        del self.config["config"]["customModels"]
        self.config["enabled"] = False
        self.write_spec()
        self.assertEqual(health.managed_hermes(self.hermes), self.config)

    def test_public_verifier_ring_requires_distinct_ed25519_spki(self):
        source = self.state / "trust.pem"
        keys = b"".join(synthetic_public(n) for n in range(16))
        source.write_bytes(keys)
        self.assertEqual(health.verifier_bytes(source), keys)
        for invalid in (b"", keys + synthetic_public(16), keys + b"extra", synthetic_public(0) * 2,
                        b" " * 8193, keys.replace(b"PUBLIC", b"PRIVATE"), keys.replace(b"MCow", b"MDow")):
            source.write_bytes(invalid)
            with self.assertRaises(ValueError):
                health.verifier_bytes(source)

    def test_only_checked_installation_pins_can_select_verifiers(self):
        self.gen.mkdir()
        verifier = self.gen / "verifier.pem"
        verifier.write_bytes(synthetic_public(0) + synthetic_public(1))
        pin = hashlib.sha256(verifier.read_bytes()).hexdigest()
        with mock.patch.dict(os.environ, {"SOBOL_VERIFIER_PUBLIC_KEY": "untrusted"}), \
                mock.patch.object(os, "execve") as execute, mock.patch.object(os, "chdir"):
            health.serve(self.gen, self.state, 3773)
            self.assertNotIn("SOBOL_VERIFIER_PUBLIC_KEY", execute.call_args.args[2])
            health.serve(self.gen, self.state, 3773, verifier_sha256=pin)
            self.assertEqual(execute.call_args.args[2]["SOBOL_VERIFIER_PUBLIC_KEY"], str(verifier.resolve()))
            verifier.write_bytes(synthetic_public(2))
            execute.reset_mock()
            with self.assertRaisesRegex(ValueError, "installed verifier pin mismatch"):
                health.serve(self.gen, self.state, 3773, verifier_sha256=pin)
            execute.assert_not_called()

    def test_reject_different_launcher_and_profile(self):
        self.config["config"]["commandPath"] = "/another/interpreter"
        self.write_spec()
        with self.assertRaisesRegex(ValueError, "unexpected Hermes provider"):
            health.config(self.gen, self.state, engineering=False)
        self.profile.write_text("{}")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            health.config(self.gen, self.state, engineering=False)
        self.assertFalse((self.state / "t3/userdata/settings.json").exists())
