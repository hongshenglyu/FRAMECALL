from fractions import Fraction
import importlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
windows=importlib.import_module("v34-02b-1")


class StubObservations:
    config={"scoring":{"near_distance":.8},"motion":{"window_ms":600}}

    def __init__(self,gap=None):
        self.frames={i:dict(frameIndex=i,timeMs=i*100,sourcePts=i*9000) for i in range(10)}
        self.gap=gap

    def supported_pair(self,index,pair,previous):
        if index not in self.frames or index==self.gap:
            return None
        return self.frames[index],.9


class CandidateOrganizationTest(unittest.TestCase):
    def test_boundary_uses_observed_separation_and_keeps_confirmation_context(self):
        self.assertEqual(windows.observed_boundary(StubObservations(),0,1,("A","B"),72000),
                         (36000,"separation"))

    def test_missing_observation_keeps_baseline_padding(self):
        self.assertEqual(windows.observed_boundary(StubObservations(gap=3),0,1,("A","B"),72000),
                         (72000,"uncertain"))

    def test_group_window_keeps_child_pair_evidence(self):
        pair=["A","B"]
        e1={"peakSourcePts":100,"pairEpisodes":[]}
        e2={"peakSourcePts":130,"pairEpisodes":[dict(pairTrackKeys=pair,
            evidenceIntervals=[dict(startFrameIndex=12,endFrameIndex=14)])]}
        w=windows.Window(10,240,tuple(dict(candidate=e) for e in (e1,e2)))
        c=dict(startPts="20",endPts="200",firstContactPts="125")
        self.assertTrue(windows.event_coverage([w],c,[dict(pair=pair,frameIndex=13)],Fraction(1,90000))["samePairComplete"])
        self.assertFalse(windows.event_coverage([w],c,[dict(pair=["A","C"],frameIndex=13)],Fraction(1,90000))["samePair"])
