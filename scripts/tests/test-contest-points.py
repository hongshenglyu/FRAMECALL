from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import importlib.util
import unittest

path=Path(__file__).resolve().parents[1]/"contest-points.py"
spec=importlib.util.spec_from_file_location("contest_points",path)
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ParticipantPointTest(unittest.TestCase):
    def test_occluded_click_keeps_both_hints_and_all_methods_pending(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            identity=dict(matchId="SYNTH",truthId="T0",partId="p",segmentId="p",timeBase="1/25")
            module.write(root/"source.json",dict(identity=identity,first=0,frames=[dict(pts=20,width=100,height=100)]))
            points=[dict(person=name,x=x,y=10,pts=20,role="FIRST_CONTACT") for name,x in (("A",10),("B",70))]
            module.write(root/"answers",dict(schema="framecall.contest-points.v1",identity=identity,reviewer="fixture",savedAt="test",firstStatus="IDENTIFIED",points=points))
            def edge(i,pair):
                return dict(truthId="T0",method="M",predictionId=i,peak=dict(sourcePts=21),proof=dict(pair=pair))
            module.write(root/"bundle",dict(matches=[dict(matchId="SYNTH",evidence=[edge("c1",["a","b"]),edge("c2",["other","b"])])]))
            trackdir=root/"p"/"p"
            trackdir.mkdir(parents=True)
            row=dict(sourcePts=20,sourceTimeBase="1/25",matchId="SYNTH",partId="p",width=100,height=100,
                     tracks=[dict(trackKey=k,x1=x,y1=0,x2=x+20,y2=30) for k,x in (("a",0),("occluded",5),("b",60))])
            (trackdir/"tracks.jsonl").write_text(module.json.dumps(row),encoding="utf8")
            module.locate(argparse.Namespace(out=root,run=root,review=root/"answers",bundle=root/"bundle",report=root/"report"))
            report=module.read(root/"report")
            self.assertEqual(report["status"],"SUGGESTIONS_ONLY")
            self.assertEqual(report["pointHints"][0]["possibleTrackKeys"],["a","occluded"])
            self.assertEqual([g["anchorHint"] for g in report["groups"]],["POSSIBLE_FIRST_PAIR","NO_CONFIRMED_ASSOCIATION"])
            self.assertNotIn("participantReview",report)

if __name__=="__main__":
    unittest.main()