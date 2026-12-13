"""Tests for caption/VO synchronisation.

The reel that prompted this module shipped with its captions a full line behind
the voice-over and still passed review at score 95, because nothing compared
caption bounds to the audio. These tests pin the acoustic verdict: captions that
sit on speech pass, captions that do not must fail loudly.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import caption_sync as cs


def _make_vo(path: str, bursts: list[tuple[float, float]], total: float = 9.0) -> None:
    """Render a WAV with speech bursts at the given intervals, silence elsewhere."""
    terms = []
    for start, end in bursts:
        terms.append(f"between(t,{start},{end})")
    expr = "0.5*sin(2*PI*440*t)*(" + "+".join(terms) + ")"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"aevalsrc='{expr}':s=16000:d={total}",
            "-ac", "1", path,
        ],
        check=True,
    )


class CaptionSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.mkdtemp(prefix="captionsync-")
        cls.vo = os.path.join(cls.tmp, "vo.wav")
        cls.bursts = [(0.0, 2.0), (3.0, 5.0), (6.0, 8.0)]
        _make_vo(cls.vo, cls.bursts, total=9.0)
        cls.segments = cs.speech_segments(cls.vo)

    def test_speech_segments_are_found(self) -> None:
        self.assertGreaterEqual(len(self.segments), 3)
        self.assertAlmostEqual(self.segments[0].start, 0.0, delta=0.15)
        self.assertAlmostEqual(self.segments[0].end, 2.0, delta=0.15)

    def test_captions_on_speech_pass(self) -> None:
        captions = [
            {"startSec": 0.0, "endSec": 3.0, "text": "one"},
            {"startSec": 3.0, "endSec": 6.0, "text": "two"},
            {"startSec": 6.0, "endSec": 9.0, "text": "three"},
        ]
        score = cs.caption_audio_score(captions, self.vo, self.segments)
        self.assertEqual(score["on_speech"], 3)
        self.assertGreaterEqual(score["ratio"], cs.MIN_ON_SPEECH_RATIO)

    def test_captions_off_speech_fail(self) -> None:
        # 2.2s and 5.2s land inside the silences: this is the desync that shipped.
        captions = [
            {"startSec": 2.2, "endSec": 3.2, "text": "late one"},
            {"startSec": 5.2, "endSec": 6.2, "text": "late two"},
        ]
        score = cs.caption_audio_score(captions, self.vo, self.segments)
        self.assertEqual(score["on_speech"], 0)
        self.assertLess(score["ratio"], cs.MIN_ON_SPEECH_RATIO)
        self.assertEqual(len(score["offenders"]), 2)

    def test_rebuild_matches_segment_count_and_lands_on_speech(self) -> None:
        script = "أول جملة here. ثاني جملة here. ثالث جملة here."
        captions = cs.build_captions_from_script(script, self.segments, audio_path=self.vo)
        self.assertEqual(len(captions), len(self.segments))
        score = cs.caption_audio_score(captions, self.vo, self.segments)
        self.assertGreaterEqual(score["ratio"], cs.MIN_ON_SPEECH_RATIO)

    def test_rebuild_keeps_every_script_word(self) -> None:
        script = "alpha beta gamma. delta epsilon. zeta eta theta iota."
        captions = cs.build_captions_from_script(script, self.segments, audio_path=self.vo)
        strip_punct = lambda value: value.replace(".", "").replace("\u060c", "")
        joined = strip_punct(" ".join(c["text"] for c in captions)).split()
        for word in strip_punct(script).split():
            self.assertIn(word, joined, f"script word {word!r} lost during rebuild")

    def test_bounds_are_ordered_and_non_empty(self) -> None:
        script = "one two three four five. six seven eight nine ten."
        captions = cs.build_captions_from_script(script, self.segments, audio_path=self.vo)
        for caption in captions:
            self.assertGreater(caption["endSec"], caption["startSec"])


if __name__ == "__main__":
    unittest.main()
