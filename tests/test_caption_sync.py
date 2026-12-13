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

    def test_rebuild_captions_start_on_speech(self) -> None:
        # Caption count is deliberately NOT asserted against segment count: with
        # capacity filling a short script yields fewer captions than segments, and
        # splitting a long one yields more. The invariant that matters is that
        # every caption begins on speech, which is checked directly here and
        # acoustically below.
        script = "أول جملة here. ثاني جملة here. ثالث جملة here."
        captions = cs.build_captions_from_script(script, self.segments, audio_path=self.vo)
        self.assertTrue(captions)
        for index, caption in enumerate(captions, start=1):
            start = caption["startSec"]
            inside = any(
                segment.start - 0.05 <= start <= segment.end + 0.05
                for segment in self.segments
            )
            self.assertTrue(inside, f"caption {index} starts at {start}s, outside every speech segment")
        score = cs.caption_audio_score(captions, self.vo, self.segments)
        self.assertGreaterEqual(score["ratio"], cs.MIN_ON_SPEECH_RATIO)

    def test_rebuild_keeps_every_script_word(self) -> None:
        script = "alpha beta gamma. delta epsilon. zeta eta theta iota."
        captions = cs.build_captions_from_script(script, self.segments, audio_path=self.vo)
        strip_punct = lambda value: value.replace(".", "").replace("\u060c", "")
        joined = strip_punct(" ".join(c["text"] for c in captions)).split()
        for word in strip_punct(script).split():
            self.assertIn(word, joined, f"script word {word!r} lost during rebuild")

    def test_peak_energy_survives_a_breath(self) -> None:
        # A caption can start inside continuous speech, right after a low dip. A
        # mean over the onset window is dragged under the floor by that dip even
        # though speech is audible; peak short-term energy must not be.
        import array

        sr = 16000
        pcm = array.array(
            "h",
            [0] * int(0.30 * sr) + [9000] * int(0.15 * sr) + [0] * int(0.15 * sr)
            + [9000] * int(0.30 * sr),
        )
        mean_energy = cs._rms(pcm, sr, 0.0, 0.60)
        peak_energy = cs._onset_energy(pcm, sr, 0.0)
        self.assertGreater(peak_energy, mean_energy * 1.5)
        self.assertGreater(peak_energy, 1000)

    def test_no_caption_exceeds_max_chars(self) -> None:
        script = (
            "alpha beta gamma delta epsilon zeta eta theta iota kappa. "
            "lambda mu nu xi omicron pi rho sigma tau upsilon phi. "
            "chi psi omega alpha beta gamma delta epsilon."
        )
        captions = cs.build_captions_from_script(script, self.segments, audio_path=self.vo)
        worst = max(len(c["text"]) for c in captions)
        self.assertLessEqual(worst, cs.MAX_CAPTION_CHARS)

    def test_split_captions_still_clear_the_readability_floor(self) -> None:
        script = (
            "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu. "
            "nu xi omicron pi rho sigma tau upsilon phi chi psi omega."
        )
        captions = cs.build_captions_from_script(script, self.segments, audio_path=self.vo)
        for index, caption in enumerate(captions, start=1):
            span = caption["endSec"] - caption["startSec"]
            floor = max(cs.MIN_PIECE_SEC, len(caption["text"]) / 22.0)
            self.assertGreaterEqual(
                round(span, 3), round(floor, 3),
                f"caption {index} needs {floor:.2f}s but has {span:.2f}s",
            )

    def test_bounds_are_ordered_and_non_empty(self) -> None:
        script = "one two three four five. six seven eight nine ten."
        captions = cs.build_captions_from_script(script, self.segments, audio_path=self.vo)
        for caption in captions:
            self.assertGreater(caption["endSec"], caption["startSec"])


if __name__ == "__main__":
    unittest.main()
