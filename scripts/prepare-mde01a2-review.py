"""Build the local, source-timed MDE-01A-2 first-review packet. Never overwrite a review."""
import csv
import json
from collections import Counter, defaultdict
from contextlib import ExitStack
from fractions import Fraction
from pathlib import Path

import av
import cv2

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "storage/experiments/mde-01a"
OUT = BASE.with_name("mde-01a-2")
SHEET = "mde01a2-subject-review.csv"
DEV = {"E2026-74AA541E7B", "E2026-05874991CE", "E2025-152F696FA9"}
FIELDS = ["true_pair_ids", "clarity_grade", "has_id_switch", "note"]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def rows(name):
    with (BASE / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def draw(image, tracks):
    occupied = []
    h, w = image.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = max(.5, h / 1550)
    for t in tracks:
        x, y, right, bottom = (round(t[k]) for k in ("x1", "y1", "x2", "y2"))
        cv2.rectangle(image, (x, y), (right, bottom), (85, 210, 245), 1)
        label = str(t["trackId"])
        (tw, th), baseline = cv2.getTextSize(label, font, scale, 1)
        width, height = tw+6, th+baseline+4
        options = []
        for top in (y-height, bottom+1, y-2*height, y):
            for left in (x, right-width):
                a = max(0, min(w-width, left))
                b = max(0, min(h-height, top))
                overlap = sum(max(0,min(a+width,cw)-max(a,c))*max(0,min(b+height,dh)-max(b,d))
                              for c,d,cw,dh in occupied)
                options.append((overlap, a, b))
        _, a, b = min(options, key=lambda p:p[0])
        occupied.append((a,b,a+width,b+height))
        cv2.line(image, (max(x,min(right,a+width//2)), max(y,min(bottom,b+height//2))),
                 (a+width//2,b+height//2), (85,210,245), 1)
        cv2.rectangle(image, (a,b), (a+width,b+height), (25,25,25), -1)
        cv2.putText(image, label, (a+3,b+th+1), font, scale, (255,255,255), 1, cv2.LINE_AA)


def encode_case(case, index, track_rows, source):
    times = [int(f["sourcePts"]) for f in index]
    tb = Fraction(case["timeBase"])
    paths = [OUT / (case["caseId"]+suffix+".mp4") for suffix in ("-source","-ids")]
    with ExitStack() as stack:
        src = stack.enter_context(av.open(str(source)))
        st = src.streams.video[0]
        assert st.time_base == tb
        st.thread_count = 2
        src.seek(times[0], stream=st, backward=True, any_frame=False)
        writers = []
        for path in paths:
            out = stack.enter_context(av.open(str(path), "w", options={"movflags":"+faststart"}))
            enc = out.add_stream("libx264", rate=st.average_rate)
            enc.width, enc.height = st.width, st.height
            enc.time_base = enc.codec_context.time_base = tb
            enc.codec_context.thread_count = 2
            enc.pix_fmt = "yuv420p"
            enc.options = {"preset":"ultrafast","crf":"16","tune":"zerolatency"}
            writers.append((out, enc))
        n = 0
        for frame in src.decode(st):
            if frame.pts < int(case["fromPts"]):
                continue
            if frame.pts > int(case["throughPts"]):
                break
            assert n < len(times) and frame.pts == times[n] and frame.time_base == tb
            r = track_rows[frame.pts]
            assert (frame.width,frame.height) == (r["width"],r["height"])
            assert (r["matchId"],r["partId"],r["segmentId"],r["frameIndex"],r["sourceTimeBase"],len(r["tracks"])) == (
                case["matchId"],case["partId"],int(case["sourceSegmentId"]),int(index[n]["frameIndex"]),
                case["timeBase"],int(index[n]["people"]))
            bgr = frame.to_ndarray(format="bgr24")
            draw(bgr, r["tracks"])
            overlay = av.VideoFrame.from_ndarray(bgr,format="bgr24")
            for (out, enc), image in zip(writers,(frame,overlay)):
                image.pts, image.time_base = times[n]-times[0], tb
                for packet in enc.encode(image):
                    out.mux(packet)
            n += 1
        assert n == len(times) == int(case["frames"])
        for out, enc in writers:
            for packet in enc.encode(None):
                out.mux(packet)
    for path in paths:
        with av.open(str(path)) as saved:
            stream = saved.streams.video[0]
            assert (stream.width,stream.height) == (r["width"],r["height"])
            actual = [f.pts*f.time_base for f in saved.decode(stream)]
            assert actual == [(pts-times[0])*tb for pts in times], path
    return {"id":case["caseId"], "part":case["partId"], "seg":case["segmentId"], "pts":times,
            "tick":float(tb), "lo":int(case["fromPts"]), "hi":int(case["throughPts"])}


def main():
    cases = rows("mde01a-32events-index.csv")
    assert len(cases) == len({c["caseId"] for c in cases}) == 32
    assert Counter(c["visibility"] for c in cases) == {"VISIBLE_CONTACT":20, "NO_VISIBLE_CONTACT":12}
    frames = defaultdict(list)
    for f in rows("mde01a-32events-frame-index.csv"):
        frames[f["caseId"]].append(f)
    assert set(frames) == {c["caseId"] for c in cases}
    manifest = read_json(ROOT/"docs/data/full-match-annotation.json")
    parts = {p["partId"]:p for m in manifest["matches"] if m["matchId"] in DEV for p in m["parts"]}
    mapping = {p["partId"]:p for p in read_json(ROOT/".codex-work/v30-11a-samples.json")}
    OUT.mkdir(exist_ok=False)
    presentation = []
    cv2.setNumThreads(1)
    for mid in sorted(DEV):
        part = mid+"-P001"
        selected = [c for c in cases if c["matchId"] == mid]
        sample = mapping[part]
        source = Path(sample["eventRoot"])/parts[part]["relativePath"]
        assert source.stat().st_size == parts[part]["sizeBytes"]
        needed = {int(f["sourcePts"]) for c in selected for f in frames[c["caseId"]]}
        track_dir = ROOT / sample["cache"] / part
        seg, = read_json(track_dir/"segments.json")
        tracks = {}
        stop = max(needed)
        with (track_dir/"tracks.jsonl").open(encoding="utf8") as f:
            for line in f:
                r = json.loads(line)
                if r["sourcePts"] > stop:
                    break
                if r["sourcePts"] in needed:
                    assert r["sourcePts"] not in tracks
                    tracks[r["sourcePts"]] = r
        assert tracks.keys() == needed
        for c in selected:
            assert c["partId"] == part and c["segmentId"] == seg["segmentId"] and c["timeBase"] == seg["timeBase"]
            assert seg["sourceStartPts"] <= int(c["fromPts"]) < int(c["throughPts"]) <= seg["sourceEndPts"]
            for f in frames[c["caseId"]]:
                assert (f["partId"],f["segmentId"],f["timeBase"]) == (part,c["segmentId"],c["timeBase"])
            presentation.append(encode_case(c, frames[c["caseId"]], tracks, source))
            print("validated both previews", c["caseId"], c["frames"], flush=True)
    by_id = {c["id"]:c for c in presentation}
    ordered = [by_id[c["caseId"]] for c in cases]
    fixed = ["caseId","matchId","partId","segmentId","timeBase","fromPts","throughPts","visibility"]
    with (OUT/SHEET).open("x",encoding="utf-8-sig",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=fixed+FIELDS)
        writer.writeheader()
        for c in cases:
            writer.writerow({k:c[k] for k in fixed})
    with (OUT/SHEET).open(encoding="utf-8-sig",newline="") as f:
        review = list(csv.DictReader(f))
        assert [r["caseId"] for r in review] == [c["caseId"] for c in cases]
        assert all(not r[k] for r in review for k in FIELDS)
    template = Path(__file__).with_name("mde01a2-review.html").read_text(encoding="utf8")
    (OUT/"index.html").write_text(template.replace("__CASES__",json.dumps(ordered)),encoding="utf8")


if __name__ == "__main__":
    main()
