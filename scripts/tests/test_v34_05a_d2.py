import importlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
d2 = importlib.import_module("v34-05a-d2")


class FullD2Test(unittest.TestCase):
    def test_resume_accepts_only_the_verified_prefix_at_original_frame_indices(self):
        plan = d2.FramePlan([10, 19, 30], 800, "1/90000", 1280, 720)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "detections.jsonl"
            path.write_text(json.dumps(plan[0]) + "\n", encoding="utf8")
            start = d2.verify_prefix(path, plan)
            self.assertEqual(start, 1)
            plan.start = start
            self.assertEqual([(r["frameIndex"],r["sourcePts"]) for r in plan], [(801,19),(802,30)])
            plan.start = 0
            path.write_text(json.dumps(plan[0]) + "\n" + json.dumps(plan[2]) + "\n", encoding="utf8")
            with self.assertRaisesRegex(ValueError, "differs at row 1"):
                d2.verify_prefix(path, plan)

    def test_ablations_select_original_features_on_the_same_track_stream(self):
        original = d2.base.read(d2.s.SETTINGS / "contact-candidates.json")
        tracks = iter([{"frameIndex":0}])
        method = "without-relative-velocity-change"
        with patch.object(d2.match,"analyze_frames",return_value={}) as analyze:
            d2.match.score_tracks(tracks,original,None,methods=(method,))
        self.assertIs(analyze.call_args.args[0],tracks)
        self.assertEqual(analyze.call_args.args[1]["methods"], {method:{
            "distance":True,"closing_speed":True,"relative_velocity_change":False}})
