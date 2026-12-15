#!/usr/bin/env python3
"""Read frozen scores, judgments and peaks. Print aggregate counts only."""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def audit(match, folder, receipts):
    votes = defaultdict(dict)
    receipt = receipts / Path(match["participantReviewRef"].replace("\\", "/")).name
    for row in read(receipt)["rows"]:
        if row["method"] == "combined":
            assert row["matchId"] == match["matchId"]
            votes[row["predictionId"]][row["truthId"]] = row["decision"]

    distances = {}
    for path in folder.glob("*/score/combined/combined.jsonl"):
        with path.open(encoding="utf8") as stream:
            for line in stream:
                c = json.loads(line)["candidate"]
                assert c["eventId"] not in distances and c["matchId"] == match["matchId"]
                distances[c["eventId"]] = c["peakEvidence"]["scoreComponents"]["combined"]["distance"]

    truth = [t for t in match["truth"] if t["visibility"] == "VISIBLE_CONTACT"]
    preds = match["predictions"]
    assert set(distances) == {p["id"] for p in preds}
    assert len({p["continuityId"] for p in preds}) == 1
    counts = Counter()
    seen = set()
    for p in preds:
        if p["outcome"] not in ("TP", "FP"):
            continue
        pid, time = p["id"], p["peakMs"]
        decisions = votes.get(pid, {})
        assert set(decisions) == {t["id"] for t in truth if abs(time - t["firstContactMs"]) <= 2000}
        seen.update(decisions)
        if p["outcome"] == "TP":
            assert decisions[p["truthId"]] == "SAME_PAIR_AND_CONTEST"
            reason = "TP"
        elif "SAME_PAIR_AND_CONTEST" in decisions.values():
            reason = "extra_confirmed"
        elif "MATCH_UNCERTAIN" in decisions.values():
            reason = "uncertain"
        elif decisions:
            assert set(decisions.values()) == {"DIFFERENT"}
            reason = "different"
        else:
            reason = "outside"
        counts[reason] += 1
        if distances[pid] >= 0.30:
            counts["distance_sufficient_" + p["outcome"]] += 1
        if any(t["startMs"] <= time < t["endMs"] for t in truth):
            counts["inside_positive_" + p["outcome"]] += 1
    counts["truth_with_nearby_peak"] = len(seen)
    assert counts["TP"] == match["metrics"]["tp"]
    assert sum(counts[k] for k in ("extra_confirmed", "uncertain", "different", "outside")) == match["metrics"]["fp"]
    return counts


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("results", type=Path, help="Score JSON under the formal root")
    cli.add_argument("receipts", type=Path)
    args = cli.parse_args()
    total = Counter()
    for m in read(args.results)["combined"]["matches"]:
        short = m["matchId"].split("-")[1][:4]
        counts = audit(m, args.results.parent / short, args.receipts)
        print(short, dict(counts))
        total.update(counts)
    print("TEST", dict(total))
