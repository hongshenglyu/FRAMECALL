"""Run one frozen test match and prepare its five inputs and human review material."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(match_id, evidence, dest):
    frozen = read(evidence/"formal-freeze.json")
    if frozen["split"].get(match_id) != "TEST" or not frozen["formalSplitFrozen"]:
        raise ValueError("Expected frozen TEST match")
    for path, expected in frozen["hash"].items():
        if digest(Path(path)) != expected:
            raise ValueError(f"Frozen input differs: {path}")
    part, = (p for p in read(evidence/"source-freeze-verified.json")["parts"] if p["matchId"] == match_id)
    video = Path(part["source"])
    index = Path("storage/annotations/full-match/frame-index")/(part["segment"]["partId"]+".json")
    if digest(video) != part["sourceSha256"] or digest(index) != part["indexSha256"]:
        raise ValueError("Frozen video or frame index differs")
    manifest = read(Path("docs/data/full-match-annotation.json"))
    metadata, = (m for m in manifest["matches"] if m["matchId"] == match_id)
    relative = Path(metadata["parts"][0]["relativePath"])
    event_root = video.parents[len(relative.parts)-1]
    if event_root/relative != video:
        raise ValueError("Source path differs from manifest")
    python = [sys.executable, "-B"]
    def execute(args, **kwargs):
        subprocess.run(args, check=True, **kwargs)
    execute(python+["scripts/v34-06b-d2.py","--match-id",match_id,"--event-root",event_root,"--out",dest])
    completed = read(dest/"complete.json")
    if completed["matchId"] != match_id or completed["frames"] != len(read(index)["frames"]["pts"]):
        raise ValueError("Incomplete frame coverage")
    execute(python+["scripts/formal-contact-v1.py",dest,dest/"formal-v1.json"])
    execute(["node","scripts/pack-formal-contact.mjs",evidence,dest])
    inputs = sorted((dest/"evaluation-inputs").glob("*.json"))
    methods = {"combined","distance-baseline","without-closing-speed","without-relative-velocity-change","V1"}
    if {p.stem for p in inputs} != methods:
        raise ValueError("Missing test method")
    material = dest/"contact-review.json"
    with material.open("xb") as out:
        execute(["node","scripts/prepare-contact-review.mjs",*inputs],stdout=out)
    match, = read(material)["matches"]
    truth, = (m for m in read(evidence/"formal-data-frozen.json")["matches"] if m["matchId"] == match_id)
    if match["truth"] != truth["truth"] or match["split"] != "TEST":
        raise ValueError("Review material differs from frozen truth")
    execute(python+["scripts/prepare-validation-review.py",evidence,dest/"review","--bundle",material])
    print("READY_FOR_HUMAN_REVIEW",dest/"review/index.html",flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("match_id")
    parser.add_argument("evidence",type=Path)
    parser.add_argument("dest",type=Path)
    run(**vars(parser.parse_args()))
