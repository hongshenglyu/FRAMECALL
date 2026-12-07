"""Summarize the frozen development queue and import the existing manual spot-check."""
import argparse
from collections import Counter
import hashlib
import importlib
import json
from math import dist
from pathlib import Path
import re

v = importlib.import_module("v34-07")
OUT = v.root / "v35-01"
TAGS = ("V1", "V2")
PTS = re.compile(rb'"sourcePts"\s*:\s*(\d+)')
LABELS = {
    "SELECTED": {"明显场边工作人员或替补", "无关近景人员", "比赛争抢", "无法判断"},
    "SCALE_LOSS": {"近端清晰争抢", "远端不可辨识", "普通轻微接触", "遮挡或证据缺失", "无法判断"},
}
VALUES = {"值得复核", "无需重点复核", "无法判断"}


def distribution(values):
    return [v.percentile(values, q) for q in (.25, .5, .75)] if values else None


def crowd(path, seeds):
    """Count a third observed track inside the existing normalized proximity gate."""
    seen = set()
    nearby = total = 0
    with path.open("rb") as stream:
        for line in stream:
            pts = int(PTS.search(line)[1])
            if pts not in seeds:
                continue
            seen.add(pts)
            observed = {t["trackKey"]: v.j.h.usable(t, v.A)
                        for t in json.loads(line)["tracks"] if t.get("detectionBbox")}
            for pair in seeds[pts]:
                a, b = (observed[k] for k in pair)
                assert a and b
                total += 1
                limit = v.A["scoring"]["near_distance"]
                nearby += any(other and k not in pair and any(
                    dist(p, other[0]) <= limit*(h+other[1])/2 for p, h in (a, b))
                    for k, other in observed.items())
    assert seen == seeds.keys()
    return nearby, total


def size_summary(peaks):
    sizes = [x["size"] for x in peaks.values() if x["size"]]
    return dict(known=len(sizes), total=len(peaks),
                small=distribution([a for a, b in sizes]), big=distribution([b for a, b in sizes]),
                ratio=distribution([a/b for a, b in sizes]))


def matches(cache, manual_manifest):
    for short, (folder, mid) in v.q.runs.items():
        parts, all_peaks, all_seeds, tagged = [], {}, [], {}
        for path in sorted((cache/short).glob("*-summary.json")):
            s = v.b.read(path)
            part = s["part"]
            data = {}
            for tag in TAGS:
                data[tag] = v.b.read(cache/short/f"{part}-{tag}.json")["processes"]
            peaks = v.b.read(cache/short/f"{part}-peaks.json")
            for record in manual_manifest:
                if record["part"] != part or record["group"] != "SELECTED":
                    continue
                tag = record["tag"]
                seed = next(x["seed"] for x in data[tag] if x["id"] == record["id"])
                assert seed["pts"] == record["pts"]
                assert any(x["id"] == record["id"] and x["window"] == record["window"] for x in data[tag])
                applicable = [t for t in TAGS if any(x["window"] == record["window"] and any(
                    h["pts"] == seed["pts"] and h["pair"] == seed["pair"] and v.j.trigger(h, v.RULES)
                    for h in x["accepted"]) for x in data[t])]
                assert tag in applicable
                tagged[record["reviewId"]] = applicable
            seeds = {}
            for p in data["V1"]:
                h = p["seed"]
                seeds.setdefault(h["pts"], []).append(h["pair"])
                all_seeds.append(h)
            base = v.root/folder/part
            if (base/part).is_dir():
                base /= part
            obs = v.b.read(base/"tracking-run.json")["observations"]
            nearby, n = crowd(base/"tracks.jsonl", seeds) if seeds else (0, 0)
            stages = s["variants"]["V1"]
            counts = stages["supportFrames"]
            support = sum(counts.get(k, 0) for k in ("missing_scale", "pass", "small", "ratio"))
            parts.append(dict(part=part, seconds=s["seconds"], frames=s["frames"], observations=obs,
                candidates=s["baseline"]["entries"], selected=stages["selected"]["entries"],
                scalePass=counts.get("pass", 0), support=support, unknown=counts.get("missing_scale", 0),
                oversize=counts.get("oversize", 0), edgeLow=counts.get("edge_low_activity", 0),
                seedEpisodes=stages["stages"].get("seed", {}).get("episodes", 0),
                nearbyThird=nearby, seeds=n, scales=size_summary(peaks)))
            all_peaks.update(peaks)
        assert sum(p["frames"] for p in parts) == v.b.read(v.root/folder/"complete.json")["frames"]
        totals = {k: sum(x[k] for x in parts) for k in parts[0] if k not in ("part", "scales")}
        assert totals["candidates"] == len(all_peaks)
        motion = {}
        for feature in v.j.MOTION:
            x = [s[feature] for s in all_seeds if s[feature] is not None]
            motion[feature] = dict(available=len(x), total=len(all_seeds), quantiles=distribution(x))
        yield short, dict(parts=parts, **totals, scales=size_summary(all_peaks), motion=motion), tagged


def classify_records(manifest, applicability, path):
    counts = {name: Counter() for name in ("V1", "V2", "COMMON")}
    completed = {}
    if path:
        export = v.b.read(path)
        if export["schema"] != "framecall.v34-07-review.v1":
            raise ValueError("Unsupported review export")
        frames = {x["reviewId"]: x for x in manifest}
        for key, result in export["records"].items():
            row = frames[key]
            if result["label"] not in LABELS[row["group"]] or result["value"] not in VALUES:
                raise ValueError(f"Invalid review classification for {key}")
            completed[key] = True
            groups = applicability[key]
            for g in (groups + ["COMMON"] if len(groups) == 2 else groups):
                counts[g][f'{row["group"]}:{result["label"]}:{result["value"]}'] += 1
    eligible = {
        g: {kind: sum(x["group"] == kind and
                      (g in applicability[x["reviewId"]] or
                       (g == "COMMON" and len(applicability[x["reviewId"]]) == 2))
                      for x in manifest) for kind in LABELS}
        for g in counts
    }
    return dict(submitted=len(completed), total=len(manifest), status="COMPLETE" if len(completed)==len(manifest)
                else "WAITING_REVIEW", eligible=eligible, judged=counts,
                activeMs=export.get("activeMs") if path else None,
                receiptSha256=hashlib.sha256(path.read_bytes()).hexdigest() if path else None)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, default=v.OUT)
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--review", type=Path)
    args = p.parse_args()
    manifest = v.b.read(args.cache/"review-manifest.json")
    assert len(manifest) == len({x["reviewId"] for x in manifest}) == 35
    assert Counter(x["group"] for x in manifest) == {"SELECTED": 20, "SCALE_LOSS": 15}
    dev = v.b.read(args.cache/"diagnostics.json")["matches"]
    applicability, analysis = {}, {}
    for short, values, tagged in matches(args.cache, manifest):
        analysis[short] = values
        applicability.update(tagged)
        print(short, values["frames"], values["selected"], flush=True)
    for row in manifest:
        if row["group"] != "SCALE_LOSS":
            continue
        candidate = next(e for x in dev.values() for e in x["coverage"]
                         if (e["part"],e["row"],e["pts"]) == (row["part"], row["sourceRow"], row["pts"]))
        applicable = [g for g in TAGS if not candidate[g][0]]
        assert row["tag"] in applicable
        applicability[row["reviewId"]] = applicable
    review = classify_records(manifest, applicability, args.review)
    args.out.mkdir(parents=True, exist_ok=True)
    v.b.write(args.out/"audit.json", dict(matches=analysis, review=review))
    print(review, flush=True)


if __name__ == "__main__":
    main()
