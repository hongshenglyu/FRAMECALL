import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
score = importlib.import_module("v34-01d-score")


class ContinuousEvidenceTest(unittest.TestCase):
    def test_window_union_counts_overlaps_once(self):
        self.assertEqual(score.interval_union([(8, 10), (2, 5), (4, 8), (12, 18)]), 14)

    def test_same_pair_requires_both_keys_in_one_episode_at_exact_sample(self):
        event = {"pairEpisodes": [{"pairTrackKeys": ["A1", "B1"], "evidenceIntervals": [
            {"startFrameIndex": 10, "endFrameIndex": 14}, {"startFrameIndex": 16, "endFrameIndex": 17}]}]}
        self.assertFalse(score.evidence_hit(event, {"pair": ["A1", "B2"], "frameIndex": 13}))
        self.assertFalse(score.evidence_hit(event, {"pair": ["A1", "B1"], "frameIndex": 15}))
        self.assertTrue(score.evidence_hit(event, {"pair": ["A1", "B1"], "frameIndex": 16}))
