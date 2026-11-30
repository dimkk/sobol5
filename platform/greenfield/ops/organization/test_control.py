import unittest

from control import parse


class OwnerClient(unittest.TestCase):
    def command(self, *words):
        _, args, body = parse(["--server", "http://127.0.0.1:1234", "--token-fd", "3", *words])
        self.assertIsNone(args.database)
        return body

    def test_historical_scope_is_exact(self):
        self.assertEqual(self.command("replay", "source", "--at", "0", "--root", "a", "--scope", "self"),
                         {"op":"replay", "branch":"source", "at":0, "root":"a", "scope":"self"})

    def test_transfer_addresses_and_revisions(self):
        self.assertEqual(self.command("transfer", "target", "--from", "source", "--source-at", "7",
                                      "--expected", "0", "--key", "report", "--decision", "verified", "--request", "move"),
                         {"op":"transfer", "branch":"target", "from":"source", "sourceAt":7,
                          "expected":0, "key":"report", "decision":"verified", "request":"move"})
