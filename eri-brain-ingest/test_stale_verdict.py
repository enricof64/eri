# SPDX-License-Identifier: MPL-2.0
"""The circuit breaker in front of stale deletion (pure)."""
from __future__ import annotations

import os
import unittest

from ingest_core.stale import stale_verdict


class TestStaleVerdict(unittest.TestCase):
    def setUp(self):
        for k in ("INGEST_STALE_MAX_COUNT", "INGEST_STALE_MAX_RATIO"):
            os.environ.pop(k, None)
            self.addCleanup(os.environ.pop, k, None)

    def test_nothing_stale_is_always_allowed(self):
        self.assertEqual(stale_verdict(0, 0), (True, ""))
        self.assertEqual(stale_verdict(10, 0, complete=False), (True, ""))

    def test_an_incomplete_traversal_never_deletes(self):
        ok, why = stale_verdict(100, 1, complete=False)
        self.assertFalse(ok)
        self.assertIn("not complete", why)

    def test_a_few_removals_pass_and_a_mass_disappearance_does_not(self):
        self.assertTrue(stale_verdict(1000, 10)[0])
        self.assertTrue(stale_verdict(100, 50)[0], "not above the count: a small archive may be emptied")
        self.assertFalse(stale_verdict(1000, 600)[0])
        self.assertTrue(stale_verdict(1000, 150)[0], "above the count but below the ratio")

    def test_thresholds_come_from_the_environment(self):
        os.environ["INGEST_STALE_MAX_COUNT"] = "5"
        os.environ["INGEST_STALE_MAX_RATIO"] = "0.5"
        self.assertTrue(stale_verdict(100, 5)[0])
        self.assertFalse(stale_verdict(100, 60)[0])
        self.assertTrue(stale_verdict(100, 40)[0])
        os.environ["INGEST_STALE_MAX_COUNT"] = "garbage"
        self.assertEqual(stale_verdict(1000, 10), (True, ""), "a bad value falls back to the default")


if __name__ == "__main__":
    unittest.main()
