"""Tests for whisper-anchored caption pacing.

These pin the two properties that were missing when captions shipped "faster than
the voice": text must advance with the spoken timeline rather than ahead of it, and
no caption may be unreadable in the window it is given.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import caption_vo as cv


SEGMENTS = [cv.Segment(0.0, 2.0), cv.Segment(2.5, 5.0), cv.Segment(5.5, 9.0)]
SCRIPT = "alpha beta gamma delta. epsilon zeta eta theta. iota kappa lambda mu nu."


def _asr_json(path: str, spans: list[tuple[float, float]]) -> None:
    entries = [
        {"offsets": {"from": int(a * 1000), "to": int(b * 1000)}, "text": "x"}
        for a, b in spans
    ]
    json.dump({"transcription": entries}, open(path, "w", encoding="utf-8"))


class CaptionVoTests(unittest.TestCase):
    def test_build_is_monotonic_and_non_overlapping(self) -> None:
        captions = cv.build(SCRIPT, SEGMENTS, audio_end=9.0)
        self.assertTrue(captions)
        for i in range(1, len(captions)):
            self.assertGreaterEqual(
                captions[i]["startSec"], captions[i - 1]["startSec"] - 1e-6,
                f"caption {i + 1} starts before caption {i}",
            )
            self.assertGreaterEqual(
                round(captions[i]["startSec"], 3), round(captions[i - 1]["endSec"], 3) - 0.05,
                f"caption {i + 1} overlaps caption {i}",
            )

    def test_build_keeps_every_script_word(self) -> None:
        captions = cv.build(SCRIPT, SEGMENTS, audio_end=9.0)
        joined = " ".join(c["text"] for c in captions).replace(".", "").split()
        for word in SCRIPT.replace(".", "").split():
            self.assertIn(word, joined)

    def test_text_pacing_tracks_speech_not_ahead_of_it(self) -> None:
        # The pacing invariant: by the time a caption appears, the share of the
        # script it represents should roughly match the share of speech elapsed.
        captions = cv.build(SCRIPT, SEGMENTS, audio_end=9.0)
        total = sum(len(c["text"]) for c in captions)
        shown = 0
        for caption in captions:
            speech_fraction = caption["startSec"] / 9.0
            text_fraction = shown / total
            self.assertLessEqual(
                text_fraction, speech_fraction + 0.35,
                f"text {text_fraction:.2f} runs ahead of speech {speech_fraction:.2f}",
            )
            shown += len(caption["text"])

    def test_load_segments_clamps_past_audio_end(self) -> None:
        tmp = tempfile.mkdtemp(prefix="vo-")
        path = os.path.join(tmp, "asr.json")
        # whisper emitted a segment at 60.24s for a 56.16s file
        _asr_json(path, [(0.0, 2.0), (55.0, 60.24)])
        segments = cv.load_segments(path, max_time=56.16)
        self.assertTrue(all(s.end <= 56.16 + 1e-6 for s in segments))
        self.assertEqual(segments[-1].end, 56.16)

    def test_verify_flags_an_unreadable_caption(self) -> None:
        report = cv.verify(
            [{"startSec": 0.0, "endSec": 0.2, "text": "a" * 40}], "a " * 20, 10.0
        )
        self.assertIn(1, report["violations"])

    def test_verify_passes_a_clean_timeline(self) -> None:
        captions = cv.build(SCRIPT, SEGMENTS, audio_end=9.0)
        report = cv.verify(captions, SCRIPT, 9.0)
        self.assertEqual(report["violations"], [])
        self.assertEqual(report["overlaps"], [])
        self.assertEqual(report["past_end"], [])


if __name__ == "__main__":
    unittest.main()
