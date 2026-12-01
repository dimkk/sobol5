"""A current native binding is insufficient to prove that it preceded an earlier resume."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'independent'))
from repair_parity_bytes import canonical, sha
from repair_parity_world import bound_before_resume


class BindingPublication(unittest.TestCase):
    def setUp(self):
        self.initial = {'commitSeq': 7, 'resultRef': {'scope': {'branchId': 'main'}}}
        self.running = {'commitSeq': 11}
        self.binding = {'thread': 't', 'run': 'r', 'attempt': 'a', 'native_session': 's', 'order_id': 'w'}
        body = {'thread': 't', 'run': 'r', 'attempt': 'a', 'nativeSession': 's', 'workOrder': 'w', 'state': 'running'}
        raw = canonical(body)
        self.row = {'seq': 10, 'branch': 'main', 'thread': 't', 'body': raw.decode(),
                    'bodySha256': sha(raw), 'digest': 'sha256:' + sha(raw)}

    def read(self, row, binding=None):
        return bound_before_resume(self.initial, self.running, binding or self.binding, [row])

    def test_committed_fresh_binding(self):
        self.assertEqual(self.read(self.row), 10)

    def test_late_stale_and_unrelated_bindings(self):
        for change in ({'seq': 7}, {'seq': 11}, {'seq': 12}, {'branch': 'other'}, {'thread': 'other'},
                       {'digest': 'sha256:' + '0'*64}, {'bodySha256': '0'*64}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.read({**self.row, **change})
        for field in self.binding:
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.read(self.row, {**self.binding, field: 'other'})
