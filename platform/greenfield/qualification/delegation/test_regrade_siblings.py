import unittest
from regrade_siblings import check_corridor, verify


class SiblingCriteria(unittest.TestCase):
    def test_equally_short_solutions_cannot_substitute_a_different_assigned_corridor(self):
        correct = b"#######\n#@$  .#\n#######\n"
        too_wide = b"########\n#@$  . #\n########\n"
        shifted = b"########\n# @$  .#\n########\n"
        for board in [correct, too_wide, shifted]:
            self.assertEqual(verify.solve(board), "RRR")
        check_corridor(correct, 7, "RRR", "RRR")
        for board, width in [(too_wide, 7), (too_wide, 8), (shifted, 8)]:
            with self.subTest(board=board,width=width), self.assertRaisesRegex(ValueError,"corridor"):
                check_corridor(board,width,"RRR","RRR")
