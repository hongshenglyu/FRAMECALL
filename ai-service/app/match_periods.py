"""Non-playing states of the top-right 小球迷 scoreboard on uploaded matches."""

import cv2
import numpy as np


# 64 x 16 binary glyphs only. No player, team or source frame data.
_TEMPLATES = {
    label: np.unpackbits(np.frombuffer(bytes.fromhex(bits), np.uint8)).reshape(16, 64)
    for label, bits in {
        'waiting': (
            '00000000000000000000000000000000000003018800000000001fe7fcc40000'
            '0000030111e500000000030110ed800000003ff110bf800000003ff7fca00000'
            '00000fc398ef800000000b4110e9800000001b63106980000000333310ef8000'
            '00000102108f8000000000000000000000000000000000000000000000000000'
        ),
        'halftime': (
            '000000000000000000000000000000000000000002c00000000000181be00000'
            '000000ff98c0000000000089b9c00000000000889bf00000000000889bf00000'
            '000000899bf00000000000ff9bf00000000000083ef000000000000806f00000'
            '0000000806b00000000000000000000000000000000000000000000000000000'
        ),
        'finished': (
            '000000000000000000000000000000000000001802c00000000000ff9be00000'
            '0000008198c000000000007f39c000000000007f1bf00000000000001bf00000'
            '000000ff9bf00000000000361bf00000000000663ef00000000000c786f00000'
            '0000000786b00000000000000000000000000000000000000000000000000000'
        ),
    }.items()
}


def mask(image):
    h, w = image.shape[:2]
    crop = image[round(.073*h):round(.109*h), round(.886*w):round(.970*w)]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, (64, 16), interpolation=cv2.INTER_AREA) < 128


def _state(image):
    if min(image.shape[:2]) < 360:
        return None
    ink = mask(image).astype(np.uint8)
    count = cv2.countNonZero(ink)
    if not count:
        return None
    # The same broadcast layout shifts slightly between seasons and resolutions.
    padded = cv2.copyMakeBorder(ink, 2, 2, 3, 3, cv2.BORDER_CONSTANT)
    best, state = .60, None
    for label, template in _TEMPLATES.items():
        overlap = round(cv2.minMaxLoc(cv2.matchTemplate(padded, template, cv2.TM_CCORR))[1])
        similarity = overlap / (count + cv2.countNonZero(template) - overlap)
        if similarity > best:
            best, state = similarity, label
    return state


class MatchPeriods:
    """Collect confirmed non-playing runs on the original, variable-rate PTS timeline."""

    def __init__(self):
        self.first = self.last = self.since = self.state = None
        self.ranges = []

    def observe(self, pts, time_base, image):
        if self.first is None:
            self.first = pts
        label = _state(image)
        gap = self.last is not None and (pts - self.last) * time_base > .25
        if self.state != label or gap:
            self._close(self.last + 1 if gap else pts)
            self.state, self.since = label, pts
        self.last, self.time_base = pts, time_base

    def _close(self, end):
        if self.state is None or (self.last - self.since) * self.time_base < .5:
            return
        # The broadcast can have a short lead-in before the scoreboard appears.
        start = self.first if self.state == 'waiting' and not self.ranges else self.since
        self.ranges.append((start, end, self.state))

    def exclusions(self):
        if self.last is None:
            return []
        self._close(self.last + 1)
        self.state = None
        spans = []
        for start, end, label in self.ranges:
            if label == 'finished':
                end = self.last + 1
            if spans and start <= spans[-1][1]:
                spans[-1][1] = max(end, spans[-1][1])
            else:
                spans.append([start, end])
        return spans
