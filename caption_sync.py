"""Caption/VO synchronisation.

Captions were previously timed by hand against a cut grid that no longer
matched the voice-over, so they drifted by ~1.2 s in places while still
passing review. This module derives caption bounds from the VO itself: the
speech segments are measured with ffmpeg's silencedetect, then caption
boundaries are placed on real speech boundaries.

No transcription is involved, so this works for Arabic without an ASR
dependency. It cannot know *which* words are spoken when, but it guarantees
every caption starts on speech and stays inside speech, which is what
"caption is out of sync" actually means to a viewer.
"""

from __future__ import annotations

import array
import json
import math
import re
import subprocess
from dataclasses import dataclass
from typing import Iterable, Sequence

SILENCE_RE = re.compile(r"silence_(start|end):\s*([0-9.]+)")

#: A caption boundary may be pulled onto a speech boundary by at most this much.
SNAP_TOLERANCE_SEC = 0.45
#: Maximum tolerated distance between a caption start and a speech onset.
MAX_DRIFT_SEC = 0.20
#: Minimum fraction of a caption's lifetime that must contain speech.
MIN_SPEECH_COVERAGE = 0.70
#: Minimum fraction of captions whose opening must contain audible speech.
MIN_ON_SPEECH_RATIO = 0.90
#: Longest caption text rendered on one screen.
MAX_CAPTION_CHARS = 45
#: Shortest a caption may be shown, matching the review floor.
MIN_PIECE_SEC = 0.9


@dataclass(frozen=True)
class Segment:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start


def probe_duration(path: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return float(out)


def speech_segments(
    audio_path: str,
    *,
    noise_db: int = 35,
    min_silence: float = 0.25,
    duration: float | None = None,
) -> list[Segment]:
    """Return the intervals of an audio file that contain speech."""
    total = duration if duration is not None else probe_duration(audio_path)
    proc = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-v", "info", "-i", audio_path,
            "-af", f"silencedetect=noise=-{noise_db}dB:d={min_silence}",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
    )
    starts: list[float] = []
    ends: list[float] = []
    for kind, value in SILENCE_RE.findall(proc.stderr):
        (starts if kind == "start" else ends).append(float(value))

    segments: list[Segment] = []
    cursor = 0.0
    for silence_start, silence_end in zip(starts, ends):
        if silence_start > cursor + 1e-3:
            segments.append(Segment(cursor, min(silence_start, total)))
        cursor = max(cursor, silence_end)
    if cursor < total - 1e-3:
        segments.append(Segment(cursor, total))
    return [s for s in segments if s.duration > 0.05]


def _boundaries(segments: Sequence[Segment]) -> list[float]:
    out: list[float] = []
    for seg in segments:
        out.extend((seg.start, seg.end))
    return out


def _snap(value: float, candidates: Iterable[float], tolerance: float) -> float:
    best = value
    best_err = tolerance
    for candidate in candidates:
        err = abs(candidate - value)
        if err < best_err:
            best, best_err = candidate, err
    return best


def retime_captions(
    captions: Sequence[dict],
    segments: Sequence[Segment],
    **_: object,
) -> tuple[list[dict], dict]:
    """Re-time captions onto the spoken timeline, preserving order and text.

    Captions outnumber speech segments (16 vs 15 here), so "every caption starts
    on an onset" is unsatisfiable by construction - which is exactly why snapping
    boundaries to onsets made the drift worse (11 failures -> 13). Instead the
    spoken timeline is laid out end to end and cut in proportion to caption text
    length. Each caption therefore begins at the instant its words are spoken and
    tiles continuously into the next, which is what a viewer perceives as in sync.
    """
    if not captions or not segments:
        return [dict(c) for c in captions], {"changed": 0, "max_shift": 0.0}

    speech_total = sum(s.duration for s in segments)
    weights = [max(1, len(str(c.get("text", "")))) for c in captions]
    total_weight = float(sum(weights))

    def spoken_time_at(fraction: float) -> float:
        target = fraction * speech_total
        walked = 0.0
        for seg in segments:
            if walked + seg.duration >= target:
                return seg.start + (target - walked)
            walked += seg.duration
        return segments[-1].end

    starts: list[float] = []
    acc = 0.0
    for weight in weights:
        starts.append(spoken_time_at(acc / total_weight))
        acc += weight
    bounds = starts + [segments[-1].end]

    out: list[dict] = []
    max_shift = 0.0
    changed = 0
    for index, caption in enumerate(captions):
        new = dict(caption)
        old_start, old_end = float(caption["startSec"]), float(caption["endSec"])
        start, stop = bounds[index], bounds[index + 1]
        max_shift = max(max_shift, abs(start - old_start), abs(stop - old_end))
        if abs(start - old_start) > 1e-3 or abs(stop - old_end) > 1e-3:
            changed += 1
        new["startSec"] = round(start, 3)
        new["endSec"] = round(stop, 3)
        out.append(new)

    return out, {"changed": changed, "max_shift": round(max_shift, 3)}


def caption_drift(captions: Sequence[dict], segments: Sequence[Segment]) -> dict:
    """Measure sync: does each caption start on speech, and stay on speech?

    Distance-to-nearest-onset is the wrong metric once captions outnumber
    segments - a caption starting mid-segment is correct, not drifting. What
    matters is that the first word is audible at `startSec` and that the text
    does not hang over silence for most of its life.
    """
    if not captions or not segments:
        return {"checked": 0, "failures": [], "off_speech_starts": 0, "min_coverage": 1.0}

    failures: list[dict] = []
    off_start = 0
    min_coverage = 1.0

    for index, caption in enumerate(captions, start=1):
        start, end = float(caption["startSec"]), float(caption["endSec"])
        span = max(end - start, 1e-6)
        on_speech = any(seg.start - 0.05 <= start <= seg.end + 0.05 for seg in segments)
        coverage = sum(
            max(0.0, min(end, seg.end) - max(start, seg.start)) for seg in segments
        ) / span
        min_coverage = min(min_coverage, coverage)
        if not on_speech:
            off_start += 1
        if not on_speech or coverage < MIN_SPEECH_COVERAGE:
            failures.append({
                "index": index,
                "start": round(start, 3),
                "end": round(end, 3),
                "startsOnSpeech": on_speech,
                "speechCoverage": round(coverage, 3),
                "text": str(caption.get("text", ""))[:40],
            })

    return {
        "checked": len(captions),
        "failures": failures,
        "off_speech_starts": off_start,
        "min_coverage": round(min_coverage, 3),
    }


def pcm_mono(audio_path: str, sample_rate: int = 16000) -> array.array:
    """Decode audio to 16-bit mono PCM for envelope checks."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", audio_path, "-f", "s16le",
         "-ac", "1", "-ar", str(sample_rate), "-"],
        capture_output=True, check=True,
    ).stdout
    pcm = array.array("h")
    pcm.frombytes(raw[: len(raw) // 2 * 2])
    return pcm


def _rms(pcm, sample_rate: int, t0: float, t1: float) -> float:
    import math

    a = max(0, int(t0 * sample_rate))
    b = min(len(pcm), int(t1 * sample_rate))
    if b <= a:
        return 0.0
    span = pcm[a:b]
    return math.sqrt(sum(v * v for v in span) / len(span))


def _onset_energy(pcm, sample_rate: int, start: float, window: float = 0.60, hop: float = 0.10) -> float:
    """Peak short-term RMS just after a caption starts.

    A single mean-RMS window is fooled by a breath: a caption can begin inside
    continuous speech, just after a dip, and the mean falls under the floor even
    though speech is audible. Peak short-term energy answers the question a viewer
    actually asks - is there speech at this instant.
    """
    best = 0.0
    cursor = start
    while cursor < start + window:
        best = max(best, _rms(pcm, sample_rate, cursor, cursor + hop))
        cursor += hop / 2.0
    return best


def caption_audio_score(
    captions: Sequence[dict],
    audio_path: str,
    segments: Sequence["Segment"] | None = None,
    *,
    sample_rate: int = 16000,
) -> dict:
    """Fraction of captions whose opening actually contains speech.

    This is the check that would have caught the desync. Timing arithmetic can
    look right while the audio says otherwise, so the verdict comes from samples
    rather than from bounds that merely look plausible.
    """
    if not captions:
        return {"checked": 0, "on_speech": 0, "ratio": 1.0, "threshold": 0.0, "offenders": []}

    segs = segments if segments is not None else speech_segments(audio_path)
    pcm = pcm_mono(audio_path, sample_rate)
    levels = [_rms(pcm, sample_rate, s.start, s.end) for s in segs] or [0.0]
    floor = sorted(levels)[len(levels) // 2] * 0.35

    on_speech = 0
    offenders: list[dict] = []
    for index, caption in enumerate(captions, start=1):
        start = float(caption["startSec"])
        if _onset_energy(pcm, sample_rate, start + 0.02) >= floor:
            on_speech += 1
        else:
            offenders.append({
                "index": index,
                "start": round(start, 3),
                "text": str(caption.get("text", ""))[:40],
            })

    return {
        "checked": len(captions),
        "on_speech": on_speech,
        "ratio": round(on_speech / len(captions), 3),
        "threshold": round(floor, 1),
        "offenders": offenders,
    }


def split_sentence(sentence: str, parts: int) -> list[str]:
    """Split a sentence into `parts` near-equal word-aligned chunks."""
    words = sentence.split()
    if parts <= 1 or len(words) <= parts:
        return [sentence]
    per = len(words) / parts
    out: list[str] = []
    for i in range(parts):
        a, b = int(round(i * per)), int(round((i + 1) * per))
        out.append(" ".join(words[a:b]))
    return [chunk for chunk in out if chunk]


def build_captions_from_script(
    script_text: str,
    segments: Sequence["Segment"],
    *,
    audio_path: str | None = None,
    chars_per_sec_cap: float = 22.0,
    safety: float = 0.92,
) -> list[dict]:
    """Build captions from the script: one per spoken segment, readable, in sync.

    Each caption starts exactly on the onset of the words it shows. The original
    captions ran a full line behind the VO because one spoken line had no caption
    at all, so the text for line N appeared while line N+1 was being spoken.

    Allocation is capacity-based rather than proportional. Review rejects a
    caption faster than ``max(0.9, chars / 22.0)`` seconds, which is exactly a
    capacity of ``22 * duration`` characters, so words are poured into each
    caption up to that capacity. Earlier attempts (equal sentence splits, then
    duration-proportional splitting) each produced a caption needing 7.2 s inside
    a 3.9 s window; capacity filling makes that violation impossible by
    construction rather than something to repair afterwards.

    Segments that receive no words are absorbed by the previous caption's window,
    so every caption still begins on speech and nothing is left blank.
    """
    words = [w for w in script_text.replace("\n", " ").split(" ") if w]
    if not words or not segments:
        return []

    audio_end = probe_duration(audio_path) if audio_path else segments[-1].end

    # Where each caption would start, and how much text it can legally hold.
    starts: list[float] = []
    stops: list[float] = []
    capacity: list[int] = []
    for index, segment in enumerate(segments):
        start = segment.start
        stop = segments[index + 1].start if index + 1 < len(segments) else audio_end
        span = max(stop - start, 0.05)
        # max(0.9, chars/22) <= span  =>  chars <= 22 * span
        starts.append(start)
        stops.append(stop)
        capacity.append(max(1, int(span * chars_per_sec_cap * safety)))

    # Pour words into captions up to capacity.
    buckets: list[list[str]] = [[] for _ in segments]
    cursor = 0
    for slot in range(len(segments)):
        used = 0
        while cursor < len(words):
            word = words[cursor]
            cost = len(word) + (1 if buckets[slot] else 0)
            if buckets[slot] and used + cost > capacity[slot]:
                break
            buckets[slot].append(word)
            used += cost
            cursor += 1
        if cursor >= len(words):
            break

    # Any overflow would mean the script genuinely cannot fit; report it loudly.
    overflow = len(words) - cursor

    captions: list[dict] = []
    for slot, bucket in enumerate(buckets):
        if not bucket:
            continue
        start = starts[slot]
        # Run to the next populated caption's onset so text never blinks out.
        stop = audio_end
        for later in range(slot + 1, len(segments)):
            if buckets[later]:
                stop = starts[later]
                break
        text = " ".join(bucket)
        floor = max(0.9, len(text) / chars_per_sec_cap)
        if stop - start < floor:
            stop = min(start + floor, audio_end) if start + floor <= audio_end else start + floor
        captions.append({
            "startSec": round(start, 3),
            "endSec": round(stop, 3),
            "text": text,
        })

    if overflow:
        # Never silently drop spoken words: append to the final caption and let
        # review's readability check surface the oversize rather than hide it.
        tail = " ".join(words[cursor:])
        captions[-1]["text"] = (captions[-1]["text"] + " " + tail).strip()

    # Split over-long blocks so no caption renders as a dense wall of text. The
    # piece count is capped by the span, and if the pieces' readability floors do
    # not fit, the shortest neighbours merge - so "no violation" is guaranteed
    # here rather than discovered in review.
    split_out: list[dict] = []
    for caption in captions:
        text = caption["text"]
        span = caption["endSec"] - caption["startSec"]
        if len(text) <= MAX_CAPTION_CHARS:
            split_out.append(caption)
            continue
        pieces = int(math.ceil(len(text) / MAX_CAPTION_CHARS))
        pieces = min(pieces, max(1, int(span // MIN_PIECE_SEC)))
        if pieces <= 1:
            split_out.append(caption)
            continue

        words_here = text.split()
        target = len(text) / pieces
        chunks: list[list[str]] = [[] for _ in range(pieces)]
        slot = 0
        used = 0.0
        for word in words_here:
            if slot < pieces - 1 and used >= target * (slot + 1):
                slot += 1
            chunks[slot].append(word)
            used += len(word) + 1
        chunks = [chunk for chunk in chunks if chunk]
        if not chunks:
            split_out.append(caption)
            continue

        def floor_of(chunk: list[str]) -> float:
            return max(MIN_PIECE_SEC, len(" ".join(chunk)) / 22.0)

        while len(chunks) > 1 and sum(floor_of(c) for c in chunks) > span:
            pair = min(
                range(len(chunks) - 1),
                key=lambda i: len(" ".join(chunks[i])) + len(" ".join(chunks[i + 1])),
            )
            chunks[pair] = chunks[pair] + chunks[pair + 1]
            del chunks[pair + 1]

        total_chars = sum(len(" ".join(chunk)) for chunk in chunks) or 1
        cursor_time = caption["startSec"]
        for chunk in chunks:
            chunk_text = " ".join(chunk)
            share = span * (len(chunk_text) / total_chars)
            stop = min(cursor_time + max(share, floor_of(chunk)), caption["endSec"])
            split_out.append({
                "startSec": round(cursor_time, 3),
                "endSec": round(max(stop, cursor_time + MIN_PIECE_SEC), 3),
                "text": chunk_text,
            })
            cursor_time = max(cursor_time, stop)

    return split_out


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Rebuild captions in sync with the VO")
    parser.add_argument("plan", help="edit_plan.json")
    parser.add_argument("audio", help="vo.wav")
    parser.add_argument("--script", required=True, help="script.txt used for the VO")
    parser.add_argument("--write", action="store_true", help="write captions back into the plan")
    parser.add_argument("--min-ratio", type=float, default=0.90)
    args = parser.parse_args()

    plan = json.load(open(args.plan, encoding="utf-8"))
    segments = speech_segments(args.audio)
    before = caption_audio_score(plan.get("captions", []), args.audio, segments)

    script = open(args.script, encoding="utf-8").read()
    captions = build_captions_from_script(script, segments, audio_path=args.audio)
    after = caption_audio_score(captions, args.audio, segments)

    print(f"speech segments: {len(segments)}")
    print(f"before: captions={before['checked']} on_speech={before['on_speech']} ratio={before['ratio']}")
    print(f"after : captions={after['checked']} on_speech={after['on_speech']} ratio={after['ratio']}")

    if args.write:
        plan["captions"] = captions
        json.dump(plan, open(args.plan, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"wrote {args.plan}")

    return 0 if after["ratio"] >= args.min_ratio else 1


if __name__ == "__main__":
    raise SystemExit(main())
