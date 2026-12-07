"""Validated PTS regions and bounded random access to observed ROI frames."""
from bisect import bisect_right
from collections.abc import Mapping
from functools import lru_cache
import json
from tempfile import TemporaryFile


class Regions:
    def __init__(self, regions, pts, first, segments):
        self.regions = sorted(regions, key=lambda r: r["startPts"])
        self.starts = [r["startPts"] for r in self.regions]
        ends = {s["sourceEndPts"] for s in segments}
        legacy_starts={r["endPts"] for r in regions if r.get("legacy")}
        legacy_ends={r["startPts"] for r in regions if r.get("legacy")}
        index = {p: first+i for i,p in enumerate(pts)}
        previous = -1
        for r in self.regions:
            lo,hi = r["startPts"],r["endPts"]
            ref,frame = r["nearReference"]
            x,y,z,w = r["near"]
            if not (r["confirmed"] is True and type(lo) is int and type(hi) is int and
                    previous <= lo < hi and 0 <= x < z <= 1 and 0 <= y < w <= 1 and
                    lo <= ref < hi and ref in index and index[ref]==frame and
                    any(s["sourceStartPts"]<=lo<hi<=s["sourceEndPts"] for s in segments) and
                    (r.get("legacy") or (lo in index or lo in legacy_starts) and
                     (hi in index or hi in ends or hi in legacy_ends))):
                raise ValueError("Invalid, overlapping or unverified ROI interval")
            previous = hi

    def __call__(self, pts):
        i = bisect_right(self.starts,pts)-1
        return self.regions[i] if i>=0 and pts<self.regions[i]["endPts"] else None


class ReadMap(Mapping):
    def __init__(self, keys, read):
        self.keys_by_index, self.read = keys, read

    def __getitem__(self, key):
        if key not in self.keys_by_index:
            raise KeyError(key)
        return self.read(key)

    def __iter__(self):
        return iter(self.keys_by_index)

    def __len__(self):
        return len(self.keys_by_index)

    def __contains__(self, key):
        return key in self.keys_by_index


class ObservationFile:
    def __init__(self, config, usable, observations):
        self.config, self.usable, self.observations = config, usable, observations
        self.offsets = {}
        self.file = TemporaryFile(mode="w+b")
        self.frames = ReadMap(self.offsets, lambda k:self.read(k)[0])
        self.tracks = ReadMap(self.offsets, lambda k:self.read(k)[1])
        self.read = lru_cache(maxsize=64)(self.load)

    def put(self, frame):
        self.last_index = frame["frameIndex"]
        self.offsets[self.last_index] = self.file.tell()
        self.file.write(json.dumps(frame,separators=(",",":")).encode("utf8")+b"\n")

    def load(self, index):
        self.file.seek(self.offsets[index])
        frame = json.loads(self.file.readline())
        return frame,{t["trackKey"]:(t,self.usable(t,self.config)) for t in frame["tracks"]}

    def supported_pair(self, index, pair, previous):
        return self.observations.supported_pair(self,index,pair,previous)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.read.cache_clear()
        self.file.close()
