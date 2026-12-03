import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
m=importlib.import_module("v34-02a-process")


class DiagnosticTest(unittest.TestCase):
    def test_media_overlap_records_union_and_both_suspicions(self):
        self.assertEqual(m.n.media_masks([(0,5,1),(3,9,2),(1,2,0),(10,12,0)]),
                         {0:2,1:3,2:4,3:2})

    def test_valley_requires_neighbor_on_both_sides(self):
        records=[dict(sourcePts=i,normalizedDistance=d) for i,d in enumerate([3,2,1])]
        self.assertIsNone(m.valley(records))
        records.append(dict(sourcePts=3,normalizedDistance=1.5))
        self.assertEqual(m.valley(records)["sourcePts"],2)

    def test_crosswalk_cannot_assign_one_track_to_two_people(self):
        track={"x1":0,"y1":0,"x2":10,"y2":10}
        self.assertIsNone(m.proposed_pair([[0,0,10,10],[1,0,10,10]],[track]))
