"""Build the fixed V1 application comparison from a completed shared CONTACT run."""

import argparse
import importlib
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    v1 = importlib.import_module("v34-07")
    completed = v1.b.read(args.run / "complete.json")
    if completed["status"] != "COMPLETED":
        raise ValueError("D2, ByteTrack and the four methods must finish before V1")
    scale = v1.b.read(v1.j.s.SETTINGS / "contact-visibility.07.dev.json")["V1"]
    segments = v1.b.read(args.run / "segments.json")
    results = []
    for segment in segments:
        part = segment["partId"]
        if sum(other["partId"] == part for other in segments) != 1:
            raise ValueError(f"V1 source requires one original continuous segment per part: {part}")
        part_run = args.run / part
        original_file = part_run / "score" / "combined" / "combined.jsonl"
        originals = dict(v1.j.source_rows(original_file))
        processes, unknown = v1.select_v1(part_run / part / "tracks.jsonl", originals, scale)
        results.append(dict(segment=segment, processes=processes, unknown=unknown))
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(dict(matchId=completed["matchId"], parts=results), stream, ensure_ascii=False)


if __name__ == "__main__":
    main()
