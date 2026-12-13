"""Build captions from real ASR word timings.

The captions shipped "faster than the voice" because their pacing came from a
capacity heuristic (fill each window with as many characters as it can legally
hold) rather than from when words are actually spoken. This module anchors every
script word to a measured time.

whisper.cpp runs locally at /home/mohamed/whisper-ammiya with an Egyptian-Ammiya
model and emits token offsets in milliseconds. Its transcript is imperfect - the
Ammiya model produced 72 words for a 111-word script, with spellings like
"البيضال" for "البيضاء" - so text is taken from the verified script and only the
*times* come from ASR. Words are aligned by fuzzy character matching and anything
unmatched is interpolated between its neighbours.
"""

from __future__ import annotations

import difflib
import json
import re
import subprocess
from dataclasses import dataclass
from typing import Sequence

DIACRITICS = re.compile(r"[\u064B-\u0652\u0670\u0640]")
PUNCT = re.compile(r"[«»\.,،!?؟…:؛\"'\(\)\[\]—\-]")

#: Shortest a caption may be shown, matching the review floor.
MIN_DURATION = 0.9


def normalize(value: str) -> str:
    """Strip diacritics, punctuation and orthographic noise for comparison."""
    text = PUNCT.sub("", DIACRITICS.sub("", value))
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    text = text.replace("ى", "ي").replace("ة", "ه")
    return text.strip()


@dataclass(frozen=True)
class TimedWord:
    text: str
    start: float
    end: float


def load_asr_words(path: str, max_time: float | None = None) -> list[TimedWord]:
    """Flatten whisper.cpp ``-ojf`` JSON into words with second offsets."""
    data = json.load(open(path, encoding="utf-8"))
    tokens = [token for seg in data.get("transcription", []) for token in (seg.get("tokens") or [])]
    words: list[TimedWord] = []
    current: dict | None = None
    for token in tokens:
        raw = token.get("text", "")
        offsets = token.get("offsets") or {}
        start = float(offsets.get("from", 0)) / 1000.0
        end = float(offsets.get("to", 0)) / 1000.0
        if raw.startswith(" ") or current is None:
            if current:
                words.append(TimedWord(current["text"], current["start"], current["end"]))
            current = {"text": raw.strip(), "start": start, "end": end}
        else:
            current["text"] += raw.strip()
            current["end"] = end
    if current:
        words.append(TimedWord(current["text"], current["start"], current["end"]))
    if max_time is not None:
        # whisper.cpp can emit timestamps past the end of the audio (here 60.24s
        # for a 56.16s file), which would place captions over silence that does
        # not exist. Anything starting after the audio is dropped, anything
        # straddling the end is clamped.
        words = [w for w in words if w.start < max_time]
        words = [
            TimedWord(w.text, w.start, min(w.end, max_time)) for w in words
        ]
    return [word for word in words if word.text]


def align(script_words: Sequence[str], asr_words: Sequence[TimedWord]) -> list[tuple[float, float]]:
    """Give every script word a (start, end) taken from the ASR timings.

    Matching is per-word on normalised text, with replacements interpolated across
    their real time span so a mis-transcribed word neither loses its slot nor
    stretches its neighbours.
    """
    script_norm = [normalize(word) for word in script_words]
    asr_norm = [normalize(word.text) for word in asr_words]
    matcher = difflib.SequenceMatcher(a=script_norm, b=asr_norm, autojunk=False)
    times: list[tuple[float, float] | None] = [None] * len(script_words)

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                word = asr_words[j1 + offset]
                times[i1 + offset] = (word.start, word.end)
        elif tag == "replace" and j2 > j1:
            span_start = asr_words[j1].start
            span_end = asr_words[j2 - 1].end
            count = i2 - i1
            step = (span_end - span_start) / max(count, 1)
            for offset in range(count):
                start = span_start + step * offset
                times[i1 + offset] = (start, start + step * 0.9)

    # Fill any gap by interpolating between the nearest timed neighbours.
    index = 0
    while index < len(times):
        if times[index] is not None:
            index += 1
            continue
        run_end = index
        while run_end < len(times) and times[run_end] is None:
            run_end += 1
        before = times[index - 1] if index > 0 else None
        after = times[run_end] if run_end < len(times) else None
        if before and after:
            low, high = before[1], after[0]
        elif before:
            low = high = before[1]
        elif after:
            low = high = after[0]
        else:
            low = high = 0.0
        count = run_end - index
        step = (high - low) / max(count, 1)
        for offset in range(count):
            start = low + step * offset
            times[index + offset] = (start, start + step * 0.9)
        index = run_end

    return [t if t else (0.0, 0.0) for t in times]


def build(
    script_words: Sequence[str],
    times: Sequence[tuple[float, float]],
    *,
    max_chars: int = 34,
    min_duration: float = 0.9,
    pad: float = 0.12,
    audio_end: float | None = None,
) -> list[dict]:
    """Group timed words into captions that start exactly when their words start."""
    # Chunk words so each caption can actually be read in the time the speaker
    # takes: never more text than 22 chars/s of its own measured span, and never
    # fewer than a readable phrase. A fixed character cap alone produced captions
    # that flashed because fast speech fits 34 chars into under a second.
    groups: list[list[int]] = []
    i = 0
    while i < len(script_words):
        j = i
        while j + 1 < len(script_words):
            candidate = script_words[i:j + 2]
            chars = len(" ".join(candidate))
            span = times[j + 1][1] - times[i][0]
            if chars > max_chars:
                break
            # Refuse to add a word the caption cannot display at a readable rate.
            if chars > 12 and chars > span * 22.0:
                break
            j += 1
            # Stop once the phrase is substantial and has had time to be read.
            if len(" ".join(script_words[i:j + 1])) >= 18 and span >= min_duration:
                break
        groups.append(list(range(i, j + 1)))
        i = j + 1

    captions: list[dict] = []
    for group in groups:
        text = " ".join(script_words[i] for i in group)
        start = times[group[0]][0]
        end = times[group[-1]][1] + pad
        captions.append({"startSec": start, "endSec": max(end, start + min_duration), "text": text})

    end_limit = audio_end if audio_end is not None else (times[-1][1] + pad if times else 0.0)
    for caption in captions:
        caption["startSec"] = round(caption["startSec"], 3)
        caption["endSec"] = round(min(caption["endSec"], end_limit) if caption["endSec"] > end_limit else caption["endSec"], 3)
        if caption["endSec"] <= caption["startSec"]:
            caption["endSec"] = round(caption["startSec"] + min_duration, 3)

    # Never let a caption overlap the next one; trim rather than shift, so starts
    # stay pinned to the spoken word.
    for i in range(len(captions) - 1):
        if captions[i]["endSec"] > captions[i + 1]["startSec"]:
            captions[i]["endSec"] = round(max(captions[i]["startSec"] + 0.35, captions[i + 1]["startSec"]), 3)

    # Enforce the readability floor without moving any start. Merging only helps
    # when a pause made the pair's combined span long enough for its combined text;
    # in genuinely fast speech merging changes nothing, which is why the chunk size
    # (MAX_CHARS) is the real lever: 43 chars needs 1.95s at review's 22 chars/s,
    # more than the speaker takes, so every fast caption flashed.
    i = 0
    while i < len(captions):
        caption = captions[i]
        floor = max(MIN_DURATION, len(caption["text"]) / 22.0)
        span = caption["endSec"] - caption["startSec"]
        if span >= floor - 1e-6:
            i += 1
            continue
        if i + 1 < len(captions):
            merged_text = caption["text"] + " " + captions[i + 1]["text"]
            merged_span = captions[i + 1]["endSec"] - caption["startSec"]
            if merged_span >= max(MIN_DURATION, len(merged_text) / 22.0) - 1e-6:
                caption["text"] = merged_text
                caption["endSec"] = captions[i + 1]["endSec"]
                captions.pop(i + 1)
                continue
        caption["endSec"] = round(min(caption["startSec"] + floor, end_limit), 3)
        i += 1
    # Tail fix: whisper's last tokens are unreliable (it emitted 60.24s for this
    # 56.16s file), so after clamping, the final captions can be left too dense to
    # read. Merge backwards from the end - merging always grows the span from the
    # earlier start, so this terminates, and a caption never moves off its word.
    while len(captions) > 1:
        offender = None
        for i in range(len(captions) - 1, -1, -1):
            caption = captions[i]
            if caption["endSec"] - caption["startSec"] < max(MIN_DURATION, len(caption["text"]) / 22.0) - 1e-6:
                offender = i
                break
        if offender is None:
            break
        if offender == 0:
            captions[0]["endSec"] = round(min(captions[0]["startSec"] + max(MIN_DURATION, len(captions[0]["text"]) / 22.0), end_limit), 3)
            break
        prev = captions[offender - 1]
        prev["text"] = (prev["text"] + " " + captions[offender]["text"]).strip()
        prev["endSec"] = captions[offender]["endSec"]
        captions.pop(offender)

    # Final normalisation. The merge passes above run after the first overlap trim
    # and can push an end past the next start, which would draw two captions at
    # once. Overlapping neighbours are folded together (keeps both readable) and
    # every bound is clamped to the audio so nothing renders past the end.
    i = 0
    while i < len(captions) - 1:
        if captions[i]["endSec"] > captions[i + 1]["startSec"] + 1e-6:
            captions[i]["text"] = (captions[i]["text"] + " " + captions[i + 1]["text"]).strip()
            captions[i]["endSec"] = captions[i + 1]["endSec"]
            captions.pop(i + 1)
            continue
        i += 1
    for caption in captions:
        caption["endSec"] = round(min(caption["endSec"], end_limit), 3)
        if caption["endSec"] <= caption["startSec"]:
            caption["endSec"] = round(min(caption["startSec"] + MIN_DURATION, end_limit), 3)

    return captions


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Caption timing from whisper word offsets")
    parser.add_argument("plan")
    parser.add_argument("script")
    parser.add_argument("asr_json")
    parser.add_argument("--audio", help="VO file, used to clamp ASR to the true duration")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    audio_end = None
    if args.audio:
        audio_end = float(subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", args.audio],
            capture_output=True, text=True, check=True,
        ).stdout.strip())

    script = open(args.script, encoding="utf-8").read()
    script_words = script.split()
    asr_words = load_asr_words(args.asr_json, max_time=audio_end)
    times = align(script_words, asr_words)
    captions = build(script_words, times, audio_end=audio_end or (times[-1][1] if times else None))

    leads = []
    for index, caption in enumerate(captions):
        first = sum(len(c["text"].split()) for c in captions[:index])
        leads.append(caption["startSec"] - times[first][0])
    print(f"asr words={len(asr_words)} script words={len(script_words)} captions={len(captions)}")
    print(f"max chars={max(len(c['text']) for c in captions)}")
    print(f"lead vs first spoken word: max={max(leads):+.3f}s mean={sum(leads)/len(leads):+.3f}s")
    bad = [i for i, c in enumerate(captions, 1) if c["endSec"] - c["startSec"] < max(MIN_DURATION, len(c["text"]) / 22.0) - 0.02]
    print(f"readability violations: {bad or 'none'}")
    print(f"words preserved: {len(script_words) == sum(len(c['text'].split()) for c in captions)}")

    if args.write:
        plan = json.load(open(args.plan, encoding="utf-8"))
        plan["captions"] = captions
        json.dump(plan, open(args.plan, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"wrote {args.plan}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
