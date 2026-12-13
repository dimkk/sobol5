import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from branch_barrier import rebind_main

class MainAdmission(unittest.TestCase):
    def test_only_a_distinct_command_for_the_same_unchanged_order(self):
        stamp = dict(branchRevision=8, policyRevision=5, activationGeneration=2)
        old = dict(requestId="old", scope={"rootId":"main-order","extent":"self"},
                   args={"reason":"main"}, expected=stamp)
        new = dict(old, requestId="fresh", expected=dict(stamp, branchRevision=9))
        state = {"entities":[{"id":"main-order","executionState":"paused"}]}
        self.assertIs(rebind_main(old,new,state,state),new)
        for delta in [{"requestId":"old"},{"scope":{"rootId":"foreign"}},{"args":{}},
                      *[{"expected":dict(stamp,**override)} for override in
                       [dict(policyRevision=6),dict(activationGeneration=3),dict(branchRevision=4)]]]:
            with self.subTest(delta=delta), self.assertRaises(AssertionError):
                rebind_main(old,dict(new,**delta),state,state)
        for changed in [{"entities":[]},{"entities":[{"id":"main-order","executionState":"running"}]}]:
            with self.subTest(changed=changed), self.assertRaises(AssertionError):
                rebind_main(old,new,state,changed)
