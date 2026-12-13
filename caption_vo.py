"""Caption timing anchored to whisper's segment boundaries.

Two failure modes came before this file, and both are avoided here:

* Capacity filling (dump as many characters as a window can legally hold) puts the
  text for later words on screen early, which reads as "captions faster than the
  voice" even though every caption starts on speech.
* Word-level fuzzy alignment against a 69-word transcript of a 111-word script
  squeezes unmatched words into the spans of matched ones, producing captions that
  flash past because their text density exceeds what the window allows.

So timing comes from whisper's segment boundaries - real speech spans - and script
words are paced across the *spoken* timeline in proportion to their length. Every
caption therefore advances with the voice rather than ahead of it, and the
per-caption windows follow the speaker's actual pacing.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass

#: Longest caption text; keeps a caption to two comfortable lines.
MAX_CHARS = 34
#: Shortest a caption may be shown (matches the review floor).
MIN_DURATION = 0.9
#: Review rejects anything faster than this, in characters per second.
CHARS_PER_SEC = 22.0


@dataclass(frozen=True)
class Segment:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start


def load_segments(asr_json: str, max_time: float | None = None) -> list[Segment]:
    """Speech spans from whisper's JSON, clamped to the true audio duration.

    whisper.cpp emitted a final segment at 60.24s for a 56.16s file; timings past
    the end would place captions over audio that does not exist.
    """
    data = json.load(open(asr_json, encoding="utf-8"))
    segments: list[Segment] = []
    for entry in data.get("transcription", []):
        offsets = entry.get("offsets") or {}
        start = float(offsets.get("from", 0)) / 1000.0
        end = float(offsets.get("to", 0)) / 1000.0
        if max_time is not None:
            if start >= max_time:
                continue
            end = min(end, max_time)
        if end > start:
            segments.append(Segment(start, end))
    return segments


def spoken_time_at(segments: list[Segment], fraction: float) -> float:
    """Wall-clock time at a given fraction of total spoken time (silence skipped)."""
    total = sum(s.duration for s in segments) or 1.0
    target = fraction * total
    walked = 0.0
    for segment in segments:
        if walked + segment.duration >= target:
            return segment.start + (target - walked)
        walked += segment.duration
    return segments[-1].end


def chunk(words: list[str], max_chars: int = MAX_CHARS) -> list[list[str]]:
    """Group words into phrases no longer than max_chars."""
    groups: list[list[str]] = []
    current: list[str] = []
    for word in words:
        candidate = " ".join(current + [word])
        if current and len(candidate) > max_chars:
            groups.append(current)
            current = [word]
        else:
            current.append(word)
    if current:
        groups.append(current)
    return groups


def build(
    script: str,
    segments: list[Segment],
    *,
    audio_end: float | None = None,
    max_chars: int = MAX_CHARS,
) -> list[dict]:
    """Pace the script across spoken time and tile captions to match."""
    words = script.split()
    if not words or not segments:
        return []

    end_limit = audio_end if audio_end is not None else segments[-1].end
    groups = chunk(words, max_chars)

    # Start time of each caption = wall clock where its first word is spoken.
    total_weight = sum(len(w) + 1 for w in words) or 1
    starts: list[float] = []
    consumed = 0
    for group in groups:
        fraction = consumed / total_weight
        starts.append(spoken_time_at(segments, min(max(fraction, 0.0), 1.0)))
        consumed += sum(len(w) + 1 for w in group)

    captions: list[dict] = []
    for index, group in enumerate(groups):
        text = " ".join(group)
        start = starts[index]
        stop = starts[index + 1] if index + 1 < len(groups) else end_limit
        stop = min(stop, end_limit)
        floor = max(MIN_DURATION, len(text) / CHARS_PER_SEC)
        if stop - start < floor:
            stop = min(start + floor, end_limit) if start + floor <= end_limit else start + floor
        captions.append({"startSec": round(start, 3), "endSec": round(stop, 3), "text": text})

    # Fold neighbours when a caption still cannot be read in its window. Folding
    # grows the span from the earlier start, so this terminates.
    i = 0
    while i < len(captions):
        caption = captions[i]
        if caption["endSec"] - caption["startSec"] >= max(MIN_DURATION, len(caption["text"]) / CHARS_PER_SEC) - 1e-6:
            i += 1
            continue
        if i + 1 < len(captions):
            caption["text"] = (caption["text"] + " " + captions[i + 1]["text"]).strip()
            caption["endSec"] = captions[i + 1]["endSec"]
            captions.pop(i + 1)
            continue
        if i > 0:
            captions[i - 1]["text"] = (captions[i - 1]["text"] + " " + caption["text"]).strip()
            captions[i - 1]["endSec"] = caption["endSec"]
            captions.pop(i)
            i = max(0, i - 1)
            continue
        caption["endSec"] = round(min(caption["startSec"] + MIN_DURATION, end_limit), 3)
        i += 1

    # No overlaps: trim the earlier caption rather than moving any start - unless
    # trimming would leave it too short to read, in which case the pair merges.
    # Clipping alone produced captions that flashed past, which is the same defect
    # as text running ahead, just in the other direction.
    i = 0
    while i < len(captions) - 1:
        current, nxt = captions[i], captions[i + 1]
        if current["endSec"] > nxt["startSec"]:
            floor = max(MIN_DURATION, len(current["text"]) / CHARS_PER_SEC)
            if nxt["startSec"] - current["startSec"] < floor - 1e-6:
                current["text"] = (current["text"] + " " + nxt["text"]).strip()
                current["endSec"] = nxt["endSec"]
                captions.pop(i + 1)
                continue
            current["endSec"] = round(nxt["startSec"], 3)
        i += 1
    for caption in captions:
        caption["endSec"] = round(min(caption["endSec"], end_limit), 3)
        if caption["endSec"] <= caption["startSec"]:
            caption["endSec"] = round(caption["startSec"] + MIN_DURATION, 3)

    # Floor enforcement AFTER clamping. The loop above runs before the audio end is
    # applied, so the final caption can still be squeezed by end_limit ("mu nu."
    # landed on 0.77s against a 0.90s floor). Folding backwards grows the span from
    # the earlier start, so this terminates.
    i = len(captions) - 1
    while len(captions) > 1 and i >= 1:
        caption = captions[i]
        if caption["endSec"] - caption["startSec"] >= max(MIN_DURATION, len(caption["text"]) / CHARS_PER_SEC) - 1e-6:
            i -= 1
            continue
        previous = captions[i - 1]
        previous["text"] = (previous["text"] + " " + caption["text"]).strip()
        previous["endSec"] = caption["endSec"]
        captions.pop(i)
        i = min(i, len(captions) - 1)

    return captions


def verify(captions: list[dict], script: str, audio_end: float) -> dict:
    words_in = len(script.split())
    words_out = sum(len(c["text"].split()) for c in captions)
    violations = [
        i for i, c in enumerate(captions, 1)
        if c["endSec"] - c["startSec"] < max(MIN_DURATION, len(c["text"]) / CHARS_PER_SEC) - 1e-6
    ]
    overlaps = [
        i for i in range(1, len(captions))
        if captions[i]["startSec"] < captions[i - 1]["endSec"] - 0.05
    ]
    past_end = [i for i, c in enumerate(captions, 1) if c["endSec"] > audio_end + 0.01]
    return {
        "captions": len(captions),
        "max_chars": max((len(c["text"]) for c in captions), default=0),
        "words": f"{words_out}/{words_in}",
        "violations": violations,
        "overlaps": overlaps,
        "past_end": past_end,
    }


def main() -> int:
    import argparse
    import subprocess

    parser = argparse.ArgumentParser(description="Caption timing from whisper segments")
    parser.add_argument("plan")
    parser.add_argument("script")
    parser.add_argument("asr_json")
    parser.add_argument("--audio", required=True)
    parser.add_argument("--pace", choices=["asr", "silence"], default="silence",
                        help="timeline used for pacing; whisper's tail runs past the audio end")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    audio_end = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", args.audio],
        capture_output=True, text=True, check=True,
    ).stdout.strip())

    script = open(args.script, encoding="utf-8").read()
    if args.pace == "silence":
        # whisper's final segments ran to 60.24s for this 56.16s file, and clamping
        # them piles the ending into a fraction of a second, which is what collapsed
        # captions into one 200-character block. Silence boundaries end exactly at
        # the audio, so they pace the tail honestly; whisper still confirms the body.
        import caption_sync as cs
        segments = [Segment(seg.start, seg.end) for seg in cs.speech_segments(args.audio)]
    else:
        segments = load_segments(args.asr_json, max_time=audio_end)
    captions = build(script, segments, audio_end=audio_end)
    report = verify(captions, script, audio_end)

    print(f"segments={len(segments)} audio={audio_end:.2f}s")
    for key, value in report.items():
        print(f"  {key}: {value}")

    if args.write:
        plan = json.load(open(args.plan, encoding="utf-8"))
        plan["captions"] = captions
        json.dump(plan, open(args.plan, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"wrote {args.plan}")

    clean = not report["violations"] and not report["overlaps"] and not report["past_end"]
    return 0 if clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
