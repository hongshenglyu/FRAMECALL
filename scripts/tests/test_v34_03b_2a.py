import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
gate = importlib.import_module("v34-03b-2a")


class NearVisibilityTest(unittest.TestCase):
    def test_draft_cannot_apply_gate_and_confirmed_scope_does_not_extend(self):
        scope = {"startPts": 100, "endPts": 200, "status": "MODEL_PROPOSED"}
        self.assertIsNone(gate.scope_for(100, [scope]))
        scope["status"] = "OWNER_CONFIRMED"
        self.assertIs(gate.scope_for(100, [scope]), scope)
        self.assertIsNone(gate.scope_for(200, [scope]))

    def test_scale_uses_smaller_subject_and_absence_keeps_unknown(self):
        self.assertEqual(gate.h_min([[.2, .3, .6], [.4, .4, .08]]), .08)
        cfg = {"scale": {"status": "SCALE_UNCALIBRATED", "minimum": None}, "confirmedRegions": []}
        self.assertEqual(gate.fallback(cfg)["G3_conservative"], "UNKNOWN")
        self.assertEqual(gate.fallback(cfg)["G3_strict"], "NOT_RUN")
