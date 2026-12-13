"""An experiment reviewer must belong to its preselected T3 provider."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import provider_mcp_scenario as provider


class ReviewerBinding(unittest.TestCase):
    def observe(self, actual, *, strength="strong", expected=None):
        def read(*args, **kwargs):
            return {"data":{"entity":{"runtimeId":"thread","nativeSessionId":"native","originId":"origin"}}}
        state = {"thread":{"activeProviderThreadId":"provider"},
                 "providerThreads":[{"id":"provider","appThreadId":"thread","ownerNodeId":None,"status":"active",
                    "providerInstanceId":actual,"providerSessionId":"session",
                    "nativeThreadRef":{"strength":strength,"nativeId":"native"}}],
                 "runs":[{"id":"run","status":"running","threadId":"thread","activeAttemptId":"attempt"}],
                 "attempts":[{"id":"attempt","runId":"run","status":"running","providerThreadId":"provider"}]}
        params = {} if expected is None else {"expected_instance":expected}
        with patch.object(provider, "public_rpc", return_value=state), patch.object(provider, "time") as clock:
            clock.monotonic.side_effect = [0,1,41]
            return provider.locate_binding(None, None, None, read, {}, "order", **params)

    def test_explicit_alternate_provider(self):
        for instance in ("opencode","opencode_alt"):
            binding = self.observe(instance, expected=instance)
            self.assertEqual(binding["providerInstanceId"],instance)
            self.assertEqual(binding["attemptId"],"attempt")
        self.assertEqual(self.observe("opencode")["providerSessionId"],"session")

    def test_missing_or_weak_identity_is_never_substituted(self):
        with self.assertRaises(TimeoutError):
            self.observe("opencode_alt")
        with self.assertRaises(TimeoutError):
            self.observe("opencode", expected="opencode_alt")
        with self.assertRaises(TimeoutError):
            self.observe("opencode_alt", strength="weak", expected="opencode_alt")
        with self.assertRaises(ValueError):
            self.observe("not_registered", expected="not_registered")
