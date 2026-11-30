import unittest

from assess import read_pinned
from invariant_evidence import coverage


class InvariantEvidence(unittest.TestCase):
    def setUp(self):
        self.pin = "a"*64
        self.raw = {"results":[{"mutantTap":"not ok 1 - preserved original predicate"}]}
        self.claim = {"invariant":"INV-05","dimension":"targeted-mutation","outcome":"observed",
                      "check":"both conflicting writers cannot commit","evidence":self.pin,
                      "pointer":"/results/0/mutantTap"}

    def run_coverage(self, claims):
        record={"invariantEvidence":claims,"observations":[self.pin]}
        signed=[("MUT-05","reviewer","receipt",record)]
        return coverage(signed,lambda pin: self.raw,read_pinned)

    def test_missing_is_explicit_and_the_scoped_finding_counts_once(self):
        empty=self.run_coverage([])
        self.assertEqual(len(empty["missing"]),77)
        result=self.run_coverage([self.claim])
        self.assertEqual(len(result["missing"]),76)
        cell,=result["cells"]["INV-05"]["targeted-mutation"]
        self.assertEqual((cell["receipt"],cell["reviewer"],cell["evidence"]),("receipt","reviewer",self.pin))

    def test_unrelated_evidence_cannot_fill_a_cell(self):
        for changes in ({"invariant":"INV-06"},{"pointer":"/results/2/mutantTap"},{"evidence":"b"*64},
                        {"dimension":"all"},{"outcome":"not_applicable"},{"outcome":"not_applicable","reason":"untested"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.run_coverage([{**self.claim,**changes}])

    def test_applicability_requires_a_signed_case_specific_finding(self):
        claim={**self.claim,"outcome":"not_applicable","dimension":"external","reason":"No external endpoint exists for this in-memory component","pointer":"/scope"}
        self.raw["scope"]={"format":"sobol.h2-invariant-applicability.v1","invariant":"INV-05","dimension":"external",
                           "precondition":"Cross-boundary I/O in the specified transition","reason":claim["reason"]}
        self.assertEqual(len(self.run_coverage([claim])["missing"]),76)
        self.raw["scope"]["dimension"]="concurrency"
        with self.assertRaises(ValueError):
            self.run_coverage([claim])
