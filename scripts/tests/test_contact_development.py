"""Synthetic checks for B's two-person evidence and source-clock windows."""
from pathlib import Path
from runpy import run_path
from math import ceil
import unittest

b = run_path(str(Path(__file__).resolve().parents[1]/"compare-contact-development.py"))


def episode(keys, ref, start, span, *, overlap=False, separation=False):
    steps = ceil(span/120)
    ranges = [dict(startFrameIndex=0,endFrameIndex=steps,startTimeMs=start,endTimeMs=start+span)]
    e = b["PairReplay"](ref,0,dict(pairTrackKeys=keys,evidenceIntervals=ranges,
                                   startTimeMs=start,endTimeMs=start+span,supportFrames=steps+1))
    e.before = e.after = e.separated = separation
    for i in range(steps+1):
        t = start+round(span*i/steps)
        e.samples.append(dict(t=t,pts=t,frame=i,xy=[[i*4,0],[i*4+4,0]],scale=100,
                              duplicate=overlap,distance=.04,score=.51,flags=[]))
    e.first_keys = e.last_keys = set(keys)
    e.finish()
    return e


class DevelopmentReplay(unittest.TestCase):
    def test_short_occlusion_is_preserved_and_comoving_duplicate_remains_auditable(self):
        duplicate = episode(["a","b"],"A",1000,120,overlap=True)
        occlusion = episode(["a","b"],"B",1000,120,overlap=True,separation=True)
        self.assertEqual(duplicate.reason,"PERSISTENT_COMOVING_OVERLAP")
        self.assertEqual(occlusion.reason,"APPROACH_AND_SEPARATION")
        self.assertEqual(episode(["a","b"],"C",1000,80).reason,"BRIEF_WEAK_MOTION")
        self.assertEqual(episode(["a","b"],"D",1000,310).reason,"CONTINUOUS_SUPPORT")
        seg = dict(partId="p",segmentId="s",timeBase="1/1000",sourceStartPts=0,sourceEndPts=4000)
        record = b["candidate"]([occlusion],seg,dict(before_ms=1500,after_ms=2000))
        self.assertTrue(record["kept"])
        self.assertLessEqual(record["context"][0],occlusion.start)
        self.assertGreaterEqual(record["context"][1],occlusion.end)
        self.assertLess(record["context"][1],record["fixed"][1])

    def test_join_requires_both_endpoints_and_a_unique_successor(self):
        left = episode(["a","b"],"A",1000,100)
        def successor(key, ref):
            e = episode(["a",key],ref,1200,100)
            for p in e.first:
                for xy in p["xy"]:
                    xy[0] += 8
            return e
        right = successor("c","B")
        self.assertEqual(list(b["groups"]([left,right])),[[left,right]])
        other = successor("d","C")
        self.assertEqual(len(list(b["groups"]([left,right,other]))),3)
        right.first[0]["xy"][1][0] += 100
        self.assertFalse(b["continuation"](left,right))
        right = successor("c","B")
        right.first_keys.add("b")
        self.assertFalse(b["continuation"](left,right))


if __name__ == "__main__":
    unittest.main()
