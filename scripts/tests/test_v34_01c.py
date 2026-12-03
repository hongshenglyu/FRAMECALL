import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
quality = importlib.import_module("v34-01c")


class SubjectMatchingTest(unittest.TestCase):
    def test_two_subjects_take_priority_over_best_single_overlap(self):
        truth = {"A": [0, 0, 10, 10], "B": [3, 0, 13, 10]}
        boxes = [[1, 0, 11, 10], [-2, 0, 8, 10]]
        self.assertEqual({label: match[0] for label, match in quality.match(truth, boxes).items()},
                         {"A": 1, "B": 0})
        self.assertEqual(set(quality.match(truth, boxes[:1])), {"A"})

    def test_equal_cardinality_uses_highest_total_overlap(self):
        truth = {"A": [0, 0, 10, 10], "B": [1, 0, 11, 10]}
        self.assertEqual(quality.match(truth, [truth["B"], truth["A"]]), {"A": (1, 1.0), "B": (0, 1.0)})

    def test_inclusive_threshold_counts_known_subject_and_excludes_unknown_partner(self):
        truth = {"A": [0, 0, 10, 10], "B": "UNKNOWN"}
        matched = quality.match(truth, [[0, 0, 5, 10], [20, 0, 30, 10]])
        self.assertEqual(matched, {"A": (0, .5)})
        row = dict(role="anchor", valid=1, matches={"A": dict(iou=.5, confidence=.8)}, gains=[], losses=[])
        stats = quality.metrics([row])
        self.assertEqual((stats["hits"], stats["subjects"], stats["pairs"], stats["anchorFrames"]), (1, 1, 0, 0))


if __name__ == "__main__":
    unittest.main()
