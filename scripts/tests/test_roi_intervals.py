import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from roi_intervals import ObservationFile, Regions
from roi_geometry import valid_near

j=importlib.import_module("v34-05a-2")


class TimelineTest(unittest.TestCase):
    def test_slanted_roi_keeps_only_feet_inside_and_rejects_crossing(self):
        shape=[[.2,.2],[.7,.3],[.9,.8],[.1,.8]]
        r=dict(startPts=0,endPts=4,near=shape,nearReference=[0,100],confirmed=True)
        segments=[{"sourceStartPts":0,"sourceEndPts":4}]
        q=Regions([r],list(range(4)),100,segments)
        self.assertEqual(j.region_at(q(1),1,[(.4,.5),(.6,.5)]),"NEAR_PLAY")
        self.assertEqual(j.region_at(q(1),1,[(.4,.5),(.8,.3)]),"BOUNDARY")
        self.assertEqual(j.region_at(q(1),1,[(.2,.2),(.6,.5)]),"NEAR_PLAY")
        self.assertFalse(valid_near([shape[0],shape[2],shape[1],shape[3]]))
        self.assertTrue(valid_near([[.1,.1],[.8,.1],[.3,.3],[.1,.8]]))

    def test_confirmed_regions_switch_without_bridging_unknown(self):
        def make(lo,hi):
            return dict(startPts=lo,endPts=hi,near=[0,0,1,1],nearReference=[lo,100+lo],confirmed=True)
        parts=[{"sourceStartPts":0,"sourceEndPts":10}]
        regions=Regions([make(0,3),make(3,5),make(7,10)],list(range(10)),100,parts)
        self.assertEqual([regions(i)["startPts"] if regions(i) else None for i in range(9)],
                         [0,0,0,3,3,None,None,7,7])
        with self.assertRaises(ValueError):
            Regions([make(0,4),make(3,5)],list(range(10)),100,parts)
        with self.assertRaises(ValueError):
            Regions([dict(make(0,3),nearReference=[0,101])],list(range(10)),100,parts)

    def test_disk_cache_preserves_supported_pair_after_eviction_and_gap(self):
        cfg=j.base.read(j.s.SETTINGS/"contact-candidates.json")
        frames=[]
        for i in range(150):
            if i==80: continue
            tracks=[]
            for key,x in (("a",10),("b",22)):
                tracks.append(dict(trackKey=key,detectionBbox=[x,0,x+10,40],
                                   x1=x,y1=0,x2=x+10,y2=40,confidence=.99))
            frames.append(dict(frameIndex=i,timeMs=i*40,sourcePts=i*3600,segmentId=0,tracks=tracks))
        expected=j.h.Observations(frames,cfg)
        with ObservationFile(cfg,j.h.usable,j.h.Observations) as actual:
            for f in frames: actual.put(f)
            for i in (*range(1,150),1):
                if i-1 not in expected.frames: continue
                self.assertEqual(actual.supported_pair(i,("a","b"),actual.frames[i-1]),
                                 expected.supported_pair(i,("a","b"),expected.frames[i-1]))
            self.assertLessEqual(actual.read.cache_info().currsize,64)
