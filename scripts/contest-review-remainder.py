"""Prepare a private, source-frame comparison for one partially reviewed contest."""
import argparse
import hashlib
import json
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from urllib.request import url2pathname
from urllib.parse import urlsplit

import av
from PIL import ImageDraw, ImageFont


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def marked(image, pairs, labels):
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("arialbd.ttf", 32)
    colors = ["#5fffd1", "#ffd250", "#ff9ee8"]
    if len(pairs) > len(colors):
        raise ValueError("Too many pairs for this display")
    for points, label, color in zip(pairs, labels, colors):
        for i, (x, y) in enumerate(points):
            draw.ellipse((x-12, y-12, x+12, y+12), outline="black", width=7)
            draw.ellipse((x-12, y-12, x+12, y+12), outline=color, width=4)
            draw.text((max(0, min(x+(16 if i else -58), image.width-65)),
                       max(0, y-45)), label+"AB"[i], fill=color, font=font,
                      stroke_width=2, stroke_fill="black")
    return image


def marked_candidates(frame, groups):
    pairs = []
    for edges in groups.values():
        e = edges[0]
        ordered = sorted(zip(e["proof"]["pair"], e["proof"]["points"], strict=True))
        pairs.append([(x*frame.width, y*frame.height) if e["method"] == "V1" else (x,y)
                      for _, (x,y) in ordered])
    return marked(frame.to_image(), pairs, [str(i+1) for i in range(len(pairs))])


def prepare(bundle, verification, pointing, out):
    pilot = verification.parent
    verified, source, points = read(verification), read(pilot/"source.json"), read(pointing)
    ref = source["identity"]
    receipt = pilot/verified["receipt"]
    if (digest(bundle) != verified["fullBundleSha256"] or digest(receipt) != verified["sha256"]
            or points["identity"] != ref or any(verified[k] != ref[k] for k in ("matchId", "truthId"))):
        raise ValueError("Input identity or verified receipt mismatch")
    previous = read(receipt)
    match = next(m for m in read(bundle)["matches"] if m["matchId"] == ref["matchId"])
    edges = [e for e in match["evidence"] if e["truthId"] == ref["truthId"]]
    key = lambda e: (e["method"], e["predictionId"])
    known = {key(r) for r in previous["rows"]}
    if (len(known) != len(previous["rows"]) or len({key(e) for e in edges}) != len(edges)
            or any(r["matchId"] != ref["matchId"] or r["truthId"] != ref["truthId"] for r in previous["rows"])
            or not known.issubset({key(e) for e in edges})):
        raise ValueError("Ambiguous previously reviewed records")
    by_pts = defaultdict(dict)
    for e in edges:
        if key(e) in known:
            continue
        for position in (e["peak"], e["window"]["start"], e["window"]["end"]):
            if any(position[k] != ref[k] for k in ("segmentId", "partId")):
                raise ValueError("This comparison requires a single physical segment")
        proof = e["proof"]
        # Only the displayed marks are grouped. Each original prediction remains individually editable.
        signature = tuple(sorted(zip(proof["pair"], map(tuple, proof["points"]))))
        if len(signature) != 2 or len({entry[0] for entry in signature}) != 2:
            raise ValueError("Missing pair coordinates")
        by_pts[e["peak"]["sourcePts"]].setdefault((e["method"] == "V1", signature), []).append(e)
    anchor = source["frames"][source["first"]]
    first = sorted((p for p in points["points"] if p["role"] == "FIRST_CONTACT"), key=lambda p:p["person"])
    if [p["person"] for p in first] != ["A","B"] or any(p["pts"] != anchor["pts"] for p in first):
        raise ValueError("Incomplete referee reference")
    out.mkdir(exist_ok=True, parents=True)
    frames = []
    targets = set(by_pts) | {anchor["pts"]}
    tb = Fraction(ref["timeBase"])
    with av.open(url2pathname(urlsplit(source["source"]).path)) as video:
        stream = video.streams.video[0]
        if stream.time_base != tb:
            raise ValueError("Unexpected source time base")
        video.seek(min(targets), stream=stream)
        for frame in video.decode(stream):
            if frame.pts not in targets:
                if frame.pts > max(targets):
                    break
                continue
            if (frame.width,frame.height) != (anchor["width"],anchor["height"]):
                raise ValueError("Source dimensions differ")
            if frame.pts == anchor["pts"]:
                marked(frame.to_image(), [[(p["x"],p["y"]) for p in first]], [""]).save(out/"anchor.jpg", quality=93)
            if frame.pts in by_pts:
                groups = by_pts[frame.pts]
                if len(groups) > 2:
                    raise ValueError("Layout supports up to two pairs per frame")
                image = marked_candidates(frame, groups)
                name = f"peak-{frame.pts}.jpg"
                image.save(out/name, quality=93)
                frames.append(dict(file=name, pts=frame.pts, pairs=list(groups.values())))
            targets.remove(frame.pts)
            if not targets:
                break
    if targets or not frames:
        raise ValueError("Incomplete source peak frames")
    data = dict(frames=frames, identity=ref, video=source["source"], origin=source["origin"],
                scale=float(tb), anchor=anchor["pts"], previous=previous, bundleHash=verified["fullBundleSha256"],
                receiptHash=verified["sha256"])
    template = (Path(__file__).parent/"match-annotation"/"contest-remainder.html").read_text(encoding="utf-8")
    (out/"index.html").write_text(template.replace("__DATA__",json.dumps(data).replace("<","\\u003c")),encoding="utf-8")
    print(f"{len(frames)} exact peak frames, {sum(len(f['pairs']) for f in frames)} displayed pairs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("bundle","verification","pointing","out"):
        parser.add_argument(arg,type=Path)
    prepare(**vars(parser.parse_args()))
