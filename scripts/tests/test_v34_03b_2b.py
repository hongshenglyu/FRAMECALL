import importlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
pilot = importlib.import_module("v34-03b-2b")


class ProcessBoundaryTest(unittest.TestCase):
    def test_brief_distance_increase_does_not_close_a_close_pair(self):
        f = pilot.sustained_separation
        self.assertEqual(f(None, 100, .9, .8, 600), (100, False))
        self.assertEqual(f(100, 500, .7, .8, 600), (None, False))
        self.assertEqual(f(700, 1299, .9, .8, 600), (700, False))
        self.assertEqual(f(700, 1300, .9, .8, 600), (700, True))

    def test_occlusion_withholds_link_and_leaves_end_unknown(self):
        class ZeroMotion:
            def __init__(self, cfg):
                pass

            def process(self, frame):
                return iter([dict(closingSpeedHeightPerSecond=0, relativeVelocityChangeHeightPerSecond=0)])

        frames = {i:dict(timeMs=100*i, sourcePts=9000*i, tracks=[]) for i in range(4)}
        obs = SimpleNamespace(frames=frames, config={
            "motion":{"window_ms":600}, "scoring":{"near_distance":.8}
        }, supported_pair=lambda i, p, old: (frames[i],.5) if i<3 else None)
        with patch.object(pilot.h.features,"FeatureStream",ZeroMotion):
            trial = pilot.inspect_pair(obs,("a","b"),0,2,3)
            unknown = pilot.inspect_pair(obs,("a","b"),0,3,3)
        self.assertTrue(trial["connected"])
        self.assertFalse(unknown["connected"])
        self.assertIsNone(unknown["endPts"])
        self.assertEqual(unknown["reason"],"UNKNOWN_OBSERVATION")
