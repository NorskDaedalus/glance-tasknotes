"""The recurring-task logic must agree with TaskNotes' own planner (see tests/tools/README.md)."""
import json
import os
import unittest

from .golden_support import run

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "tasknotes_plan_golden.json")


class GoldenPlans(unittest.TestCase):
    def test_port_matches_tasknotes(self):
        with open(FIXTURE) as handle:
            items = json.load(handle)
        self.assertGreater(len(items), 300)
        failures = []
        for item in items:
            diff = run(item["scenario"], item["expected"])
            if diff:
                failures.append((item["scenario"]["task"], item["scenario"]["target"], diff))
        self.assertEqual(failures[:3], [], f"{len(failures)} of {len(items)} scenarios differ from TaskNotes")


if __name__ == "__main__":
    unittest.main()
