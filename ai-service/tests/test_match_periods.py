"""Synthetic scoreboard-only fixtures for the production playback boundary."""
from fractions import Fraction
from unittest import TestCase

import cv2
import numpy as np

from app.match_periods import MatchPeriods, _TEMPLATES


def scoreboard(label, height=720):
    width = height * 16 // 9
    frame = np.full((height, width, 3), 235, np.uint8)
    if label:
        crop = frame[round(.073*height):round(.109*height), round(.886*width):round(.970*width)]
        strokes = 235 - _TEMPLATES[label] * 230
        crop[:] = cv2.resize(strokes, crop.shape[1::-1])[:, :, None]
    return frame


class MatchPeriodsTest(TestCase):
    def observe(self, states, height=720):
        match = MatchPeriods()
        pts = 173
        for label, frames in states:
            frame = scoreboard(label, height)
            for _ in range(frames):
                match.observe(pts, Fraction(1, 1000), frame)
                pts += 100
        return match.exclusions()

    def test_ignore_lead_in_halftime_and_closing_footage(self):
        for height in (720, 1080):
            with self.subTest(height=height):
                states = [(None, 2), ('waiting', 8), (None, 10), ('halftime', 10),
                          (None, 20), ('finished', 8), (None, 2)]
                self.assertEqual(self.observe(states), [[173, 1173], [2173, 3173], [5173, 6074]])

    def test_clip_starting_at_halftime_keeps_second_half(self):
        self.assertEqual(self.observe([('halftime', 10), (None, 30)]), [[173, 1173]])

    def test_no_clock_or_single_frame_does_not_remove_play(self):
        self.assertEqual(self.observe([(None, 20), ('finished', 1), (None, 10)]), [])
