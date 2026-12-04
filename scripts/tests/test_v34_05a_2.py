import importlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
joint=importlib.import_module("v34-05a-2")
RULES={"triggerScore":.60,"maintainScore":.50}


def hit(index, pair, score, region, key):
    return dict(i=index,pts=index*9000,pair=pair,uid=(key,0),score=score,region=region)


def observations():
    frames={i:dict(timeMs=100*i, sourcePts=9000*i) for i in range(9)}
    return SimpleNamespace(frames=frames,supported_pair=lambda i,p,prev:(frames[i],.5),
       config={"scoring":{"near_distance":.8},"motion":{"window_ms":600},"merging":{"shared_anchor_gap_ms":200}})


class JointRulesTest(unittest.TestCase):
    def test_far_peak_cannot_trigger_when_actual_near_support_is_below_trigger(self):
        hits=[hit(1,("a","b"),.75,"OTHER_PLAY","x"),hit(2,("a","b"),.59,"NEAR_PLAY","x")]
        self.assertEqual(joint.organize(hits,observations(),{"x":{"window":(0,72000)}},RULES),[])

    def test_maintenance_does_not_use_detached_historical_actor(self):
        hits=[hit(1,("a","b"),.60,"NEAR_PLAY","x"),hit(2,("a","b"),.51,"BOUNDARY","y"),
              hit(3,("a","c"),.55,"NEAR_PLAY","z"),hit(4,("b","d"),.59,"NEAR_PLAY","w"),
              hit(5,("a","c"),.49,"NEAR_PLAY","v")]
        original={k:{"window":(0,72000)} for k in "xyzwv"}
        p,=joint.organize(hits,observations(),original,RULES)
        self.assertEqual(p["candidateIds"],["x","y","z"])
        self.assertEqual(p["endReason"],"UNKNOWN_W0_END")

    def test_roi_validity_is_half_open_and_frame_local(self):
        scope={"startPts":1,"endPts":3,"near":[0,.5,1,1]}
        self.assertEqual(joint.region_at(scope,2,[(.5,.6),(.5,.7)]),"NEAR_PLAY")
        self.assertEqual(joint.region_at(scope,2,[(.5,.6),(.5,.4)]),"BOUNDARY")
        self.assertEqual(joint.region_at(scope,3,[(.5,.6),(.5,.7)]),"UNKNOWN")
