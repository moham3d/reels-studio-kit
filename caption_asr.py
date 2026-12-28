"""Build captions from real ASR word timings (e.g. VRAM Gateway Whisper verbose_json).

The captions shipped "faster than the voice" because their pacing came from a
capacity heuristic (fill each window with as many characters as it can legally
hold) rather than from when words are actually spoken. This module anchors every
script word to a measured time.

Text is taken from the verified script and only the *times* come from ASR.
Words are aligned by fuzzy character matching and anything unmatched is
interpolated between its neighbours.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import signal
import subprocess
from dataclasses import dataclass
from typing import Any, Sequence

DEFAULT_WHISPER_PYTHON = os.environ.get(
    "REELS_WHISPER_PYTHON",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".venv-gpu", "bin", "python"),
)
DEFAULT_WHISPER_MODEL = os.environ.get(
    "REELS_WHISPER_MODEL",
    "/media/data/models/whisper-large-v3-turbo-gguf/whisper-large-v3-turbo-F16.gguf",
)
DEFAULT_WHISPER_BACKEND = os.environ.get("REELS_WHISPER_BACKEND", "cuda")

_TRANSCRIBE_SNIPPET = r"""
import json, sys, numpy as np, transcribe_cpp

model_path = sys.argv[1]
backend = sys.argv[2]
language = sys.argv[3] or None
timestamps = sys.argv[4] if len(sys.argv) > 4 and sys.argv[4] else "auto"

raw = sys.stdin.buffer.read()
pcm = np.frombuffer(raw, dtype=np.float32)
duration_sec = round(float(len(pcm)) / 16000.0, 3)

kwargs = {"backend": backend, "timestamps": timestamps}
if language:
    kwargs["language"] = language

def _is_unsupported_ts(exc):
    return (
        type(exc).__name__ == "UnsupportedRequest"
        and "timestamp granularity" in str(exc).lower()
    )

tried_auto_backend = backend == "auto"
tried_auto_ts = kwargs["timestamps"] not in ("word", "token")
while True:
    try:
        res = transcribe_cpp.transcribe(model_path, pcm, **kwargs)
        break
    except Exception as exc:
        if _is_unsupported_ts(exc) and not tried_auto_ts:
            tried_auto_ts = True
            kwargs["timestamps"] = "auto"
            continue
        if not tried_auto_backend and type(exc).__name__ != "UnsupportedRequest":
            tried_auto_backend = True
            backend = "auto"
            kwargs["backend"] = "auto"
            continue
        raise

segments = []
for idx, seg in enumerate(getattr(res, "segments", None) or []):
    t0 = int(getattr(seg, "t0_ms", 0) or 0)
    t1 = int(getattr(seg, "t1_ms", 0) or 0)
    txt = str(getattr(seg, "text", "") or "").strip()
    if txt:
        segments.append({
            "index": idx,
            "start": round(t0 / 1000.0, 3),
            "end": round(t1 / 1000.0, 3),
            "t0_ms": t0,
            "t1_ms": t1,
            "text": txt,
        })

tokens = []
for idx, tok in enumerate(getattr(res, "tokens", None) or []):
    t0 = int(getattr(tok, "t0_ms", 0) or 0)
    t1 = int(getattr(tok, "t1_ms", 0) or 0)
    p_raw = getattr(tok, "p", None)
    p_val = None if p_raw is None else round(max(0.0, min(1.0, float(p_raw))), 4)
    seg_i = getattr(tok, "seg_index", None)
    word_i = getattr(tok, "word_index", None)
    tokens.append({
        "index": idx,
        "text": str(getattr(tok, "text", "") or ""),
        "id": int(getattr(tok, "id", 0) or 0),
        "p": p_val,
        "t0_ms": t0,
        "t1_ms": t1,
        "start": round(t0 / 1000.0, 3),
        "end": round(t1 / 1000.0, 3),
        "seg_index": int(seg_i) if seg_i is not None else -1,
        "word_index": int(word_i) if word_i is not None else -1,
    })

words = []
for idx, w in enumerate(getattr(res, "words", None) or []):
    t0 = int(getattr(w, "t0_ms", 0) or 0)
    t1 = int(getattr(w, "t1_ms", 0) or 0)
    txt = str(getattr(w, "text", "") or "").strip()
    if not txt:
        continue
    seg_i = getattr(w, "seg_index", None)
    first_tok_raw = getattr(w, "first_token", None)
    n_tok_raw = getattr(w, "n_tokens", None)
    first_tok = int(first_tok_raw) if first_tok_raw is not None else -1
    n_tok = int(n_tok_raw) if n_tok_raw is not None else 0
    member_probs = []
    if first_tok >= 0 and n_tok > 0:
        end_tok = min(len(tokens), first_tok + n_tok)
        for tok_dict in tokens[first_tok:end_tok]:
            if tok_dict["p"] is not None:
                member_probs.append(float(tok_dict["p"]))
    if not member_probs:
        for tok_dict in tokens:
            if tok_dict["word_index"] == idx and tok_dict["p"] is not None:
                member_probs.append(float(tok_dict["p"]))
    avg_p = (sum(member_probs) / len(member_probs)) if member_probs else 1.0
    words.append({
        "text": txt,
        "start": round(t0 / 1000.0, 3),
        "end": round(t1 / 1000.0, 3),
        "t0_ms": t0,
        "t1_ms": t1,
        "seg_index": int(seg_i) if seg_i is not None else 0,
        "first_token": first_tok,
        "n_tokens": n_tok,
        "confidence": round(max(0.0, min(1.0, avg_p)), 3),
    })

payload = {
    "engine": "transcribe_cpp",
    "model": model_path,
    "backend": backend,
    "language": getattr(res, "language", None) or language or "",
    "duration_sec": duration_sec,
    "requested_timestamps": timestamps,
    "effective_timestamps": kwargs["timestamps"],
    "timestamp_kind": str(getattr(res, "timestamp_kind", "") or ""),
    "text": str(getattr(res, "text", "") or "").strip(),
    "segments": segments,
    "words": words,
    "tokens": tokens,
}
sys.stdout.write(json.dumps(payload, ensure_ascii=False))
"""


def _terminate_proc_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=3)
    except Exception:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            proc.wait(timeout=2)
        except Exception:
            pass


def transcribe_local_whisper(
    audio_path: str,
    *,
    language: str = "ar",
    timestamps: str = "auto",
    model_path: str | None = None,
    backend: str | None = None,
    python_bin: str | None = None,
    out_json_path: str | None = None,
    timeout_sec: int = 180,
    use_vram_lock: bool = True,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Transcribe an audio file locally using CUDA whisper-large-v3-turbo via transcribe_cpp."""
    if not audio_path or not os.path.isfile(audio_path):
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    py_bin = python_bin or DEFAULT_WHISPER_PYTHON
    mdl = model_path or DEFAULT_WHISPER_MODEL
    bck = backend or DEFAULT_WHISPER_BACKEND

    if not os.path.isfile(py_bin):
        raise FileNotFoundError(f"Whisper Python interpreter not found: {py_bin}")
    if not os.path.isfile(mdl):
        raise FileNotFoundError(f"Whisper GGUF model not found: {mdl}")

    ff = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-loglevel", "error",
            "-i", audio_path,
            "-f", "f32le", "-acodec", "pcm_f32le",
            "-ac", "1", "-ar", "16000", "pipe:1",
        ],
        capture_output=True,
        timeout=timeout_sec,
    )
    if ff.returncode != 0 or not ff.stdout:
        err = ff.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg PCM extraction failed: {err or 'empty output'}")

    _jq = None
    _vram_lock = None
    try:
        import job_queue as _jq_mod
        _jq = _jq_mod
        if use_vram_lock:
            _vram_lock = _jq_mod.gpu_vram_lock
    except Exception:
        _jq = None
        _vram_lock = None

    def _run_whisper_proc() -> tuple[int, bytes, bytes]:
        proc = subprocess.Popen(
            [py_bin, "-c", _TRANSCRIBE_SNIPPET, mdl, bck, language or "", timestamps or "auto"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        if job_id and _jq is not None:
            _jq.queue.attach_process(job_id, proc)
        try:
            out_b, err_b = proc.communicate(input=ff.stdout, timeout=timeout_sec)
            return proc.returncode, out_b or b"", err_b or b""
        except subprocess.TimeoutExpired:
            _terminate_proc_group(proc)
            raise RuntimeError(f"transcribe_cpp timed out after {timeout_sec}s")
        except BaseException:
            if proc.poll() is None:
                _terminate_proc_group(proc)
            raise
        finally:
            if job_id and _jq is not None:
                _jq.queue.detach_process(job_id)

    if _vram_lock is not None:
        with _vram_lock:
            rc, stdout_b, stderr_b = _run_whisper_proc()
    else:
        rc, stdout_b, stderr_b = _run_whisper_proc()

    if rc != 0:
        err = stderr_b.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"transcribe_cpp failed (rc={rc}): {err[-600:]}")

    stdout_txt = stdout_b.decode("utf-8", errors="replace").strip()
    if not stdout_txt:
        raise RuntimeError("transcribe_cpp returned empty stdout.")

    # Guard against any stray non-JSON prefix on stdout
    start_idx = stdout_txt.find("{")
    if start_idx > 0:
        stdout_txt = stdout_txt[start_idx:]
    data = json.loads(stdout_txt)

    if not (isinstance(data.get("words"), list) and data["words"]):
        if isinstance(raw_words := _extract_words_from_asr_dict(data, max_time=None), list):
            data["words"] = raw_words

    if out_json_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_json_path)), exist_ok=True)
        tmp_path = f"{out_json_path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, out_json_path)

    return data


_TRANSCRIBE_SEGMENTS_SNIPPET = r"""
import json, sys, numpy as np, transcribe_cpp

model_path = sys.argv[1]
backend = sys.argv[2]
language = sys.argv[3] or None
meta = json.loads(sys.argv[4])
pad_sec = float(meta.get("pad_sec", 0.08))
segs_in = meta.get("segments") or []

raw = sys.stdin.buffer.read()
pcm = np.frombuffer(raw, dtype=np.float32)
sr = 16000
duration_sec = round(float(len(pcm)) / sr, 3)

try:
    model = transcribe_cpp.Model(model_path, backend=backend)
    used_backend = backend
except Exception:
    if backend != "auto":
        model = transcribe_cpp.Model(model_path, backend="auto")
        used_backend = "auto"
    else:
        raise

out_segments = []
out_words = []
texts = []
for idx, seg in enumerate(segs_in):
    s0 = max(0.0, min(duration_sec, float(seg["start"])))
    s1 = max(s0, min(duration_sec, float(seg["end"])))
    if s1 <= s0:
        continue
    p0 = max(0.0, s0 - pad_sec)
    p1 = min(duration_sec, s1 + pad_sec)
    clip_pcm = pcm[int(p0 * sr):int(p1 * sr)]
    if len(clip_pcm) < int(0.10 * sr):
        continue
    kwargs = {}
    if language:
        kwargs["language"] = language
    res = transcribe_cpp.transcribe(model, clip_pcm, **kwargs)
    txt = str(getattr(res, "text", "") or "").strip()
    if not txt:
        continue
    texts.append(txt)
    out_segments.append({
        "index": len(out_segments),
        "start": round(s0, 3),
        "end": round(s1, 3),
        "t0_ms": int(round(s0 * 1000.0)),
        "t1_ms": int(round(s1 * 1000.0)),
        "text": txt,
    })
    toks = txt.split()
    if toks:
        weights = [max(1, len(w)) for w in toks]
        total_w = float(sum(weights))
        span = max(0.02, s1 - s0)
        cursor = s0
        for w_i, (tok, weight) in enumerate(zip(toks, weights)):
            w_end = s1 if w_i == len(toks) - 1 else min(s1, cursor + span * (weight / total_w))
            out_words.append({
                "text": tok,
                "start": round(cursor, 3),
                "end": round(max(cursor, w_end), 3),
                "seg_index": len(out_segments) - 1,
                "confidence": 0.85,
            })
            cursor = max(cursor, w_end)

payload = {
    "engine": "transcribe_cpp",
    "model": model_path,
    "backend": used_backend,
    "language": language or "",
    "duration_sec": duration_sec,
    "requested_timestamps": "word",
    "effective_timestamps": "speech_segment",
    "timestamp_kind": "segment",
    "text": " ".join(texts).strip(),
    "segments": out_segments,
    "words": out_words,
}
sys.stdout.write(json.dumps(payload, ensure_ascii=False))
"""


def transcribe_segments_local_whisper(
    audio_path: str,
    segments: Sequence[dict[str, float]],
    *,
    language: str = "ar",
    pad_sec: float = 0.08,
    model_path: str | None = None,
    backend: str | None = None,
    python_bin: str | None = None,
    timeout_sec: int = 240,
    use_vram_lock: bool = True,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Transcribe pre-detected speech bursts locally with one shared transcribe_cpp model load.

    Prevents dead-air blending in multi-take raw recordings and anchors every burst's
    text/words strictly inside the measured silencedetect speech boundaries.
    """
    if not audio_path or not os.path.isfile(audio_path):
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    py_bin = python_bin or DEFAULT_WHISPER_PYTHON
    mdl = model_path or DEFAULT_WHISPER_MODEL
    bck = backend or DEFAULT_WHISPER_BACKEND
    if not os.path.isfile(py_bin):
        raise FileNotFoundError(f"Whisper Python interpreter not found: {py_bin}")
    if not os.path.isfile(mdl):
        raise FileNotFoundError(f"Whisper GGUF model not found: {mdl}")

    ff = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-loglevel", "error",
            "-i", audio_path,
            "-f", "f32le", "-acodec", "pcm_f32le",
            "-ac", "1", "-ar", "16000", "pipe:1",
        ],
        capture_output=True,
        timeout=timeout_sec,
    )
    if ff.returncode != 0 or not ff.stdout:
        err = ff.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg PCM extraction failed: {err or 'empty output'}")

    _jq = None
    _vram_lock = None
    try:
        import job_queue as _jq_mod
        _jq = _jq_mod
        if use_vram_lock:
            _vram_lock = _jq_mod.gpu_vram_lock
    except Exception:
        _jq = None
        _vram_lock = None

    meta_json = json.dumps({"pad_sec": float(pad_sec), "segments": list(segments)})

    def _run_proc() -> tuple[int, bytes, bytes]:
        proc = subprocess.Popen(
            [py_bin, "-c", _TRANSCRIBE_SEGMENTS_SNIPPET, mdl, bck, language or "", meta_json],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        if job_id and _jq is not None:
            _jq.queue.attach_process(job_id, proc)
        try:
            out_b, err_b = proc.communicate(input=ff.stdout, timeout=timeout_sec)
            return proc.returncode, out_b or b"", err_b or b""
        except subprocess.TimeoutExpired:
            _terminate_proc_group(proc)
            raise RuntimeError(f"transcribe_cpp segment pass timed out after {timeout_sec}s")
        except BaseException:
            if proc.poll() is None:
                _terminate_proc_group(proc)
            raise
        finally:
            if job_id and _jq is not None:
                _jq.queue.detach_process(job_id)

    if _vram_lock is not None:
        with _vram_lock:
            rc, stdout_b, stderr_b = _run_proc()
    else:
        rc, stdout_b, stderr_b = _run_proc()

    if rc != 0:
        err = stderr_b.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"transcribe_cpp segment pass failed (rc={rc}): {err[-600:]}")

    stdout_txt = stdout_b.decode("utf-8", errors="replace").strip()
    start_idx = stdout_txt.find("{")
    if start_idx > 0:
        stdout_txt = stdout_txt[start_idx:]
    return json.loads(stdout_txt)


def _extract_words_from_asr_dict(data: dict[str, Any], max_time: float | None = None) -> list[dict[str, Any]]:
    """Build monotonic non-overlapping word-level timings [{text, start, end, confidence}]."""
    words: list[dict[str, Any]] = []

    if isinstance(data.get("words"), list) and data["words"]:
        for item in data["words"]:
            if not isinstance(item, dict):
                continue
            txt = str(item.get("text") or item.get("word") or "").strip()
            if not txt:
                continue
            try:
                s = max(0.0, float(item.get("start", 0.0)))
                e = max(s, float(item.get("end", s)))
                conf = float(item.get("confidence", item.get("prob", 1.0)))
            except (TypeError, ValueError):
                continue
            words.append({"text": txt, "start": round(s, 3), "end": round(e, 3), "confidence": round(max(0.0, min(1.0, conf)), 3)})
    elif isinstance(data.get("segments"), list) and data["segments"]:
        for seg in data["segments"]:
            if not isinstance(seg, dict):
                continue
            if isinstance(seg.get("words"), list) and seg["words"]:
                for item in seg["words"]:
                    if not isinstance(item, dict):
                        continue
                    txt = str(item.get("text") or item.get("word") or "").strip()
                    if not txt:
                        continue
                    try:
                        s = max(0.0, float(item.get("start", 0.0)))
                        e = max(s, float(item.get("end", s)))
                        conf = float(item.get("confidence", item.get("prob", 1.0)))
                    except (TypeError, ValueError):
                        continue
                    words.append({"text": txt, "start": round(s, 3), "end": round(e, 3), "confidence": round(max(0.0, min(1.0, conf)), 3)})
                continue
            seg_text = str(seg.get("text") or "").strip()
            if not seg_text:
                continue
            seg_words = seg_text.split()
            if not seg_words:
                continue
            if "start" in seg and "end" in seg:
                s0 = float(seg["start"])
                s1 = float(seg["end"])
            else:
                s0 = float(seg.get("t0_ms", 0)) / 1000.0
                s1 = float(seg.get("t1_ms", 0)) / 1000.0
            span = max(0.05, s1 - s0)
            weights = [max(1, len(normalize(w))) for w in seg_words]
            total_w = float(sum(weights))
            seg_conf = float(seg.get("confidence", seg.get("avg_logprob_conf", 0.85)))
            cursor = s0
            for w, weight in zip(seg_words, weights):
                dur = span * (weight / total_w)
                words.append({
                    "text": w,
                    "start": round(cursor, 3),
                    "end": round(cursor + dur, 3),
                    "confidence": round(max(0.0, min(1.0, seg_conf)), 3),
                })
                cursor += dur
    elif isinstance(data.get("transcription"), list):
        tokens = [token for seg in data.get("transcription", []) for token in (seg.get("tokens") or [])]
        current: dict[str, Any] | None = None
        for token in tokens:
            raw = token.get("text", "")
            offsets = token.get("offsets") or {}
            start = float(offsets.get("from", 0)) / 1000.0
            end = float(offsets.get("to", 0)) / 1000.0
            prob = float(token.get("p", token.get("confidence", 0.9)) or 0.9)
            if raw.startswith(" ") or current is None:
                if current:
                    words.append({
                        "text": current["text"],
                        "start": round(current["start"], 3),
                        "end": round(current["end"], 3),
                        "confidence": round(max(0.0, min(1.0, sum(current["probs"]) / len(current["probs"]))), 3),
                    })
                current = {"text": raw.strip(), "start": start, "end": end, "probs": [prob]}
            else:
                current["text"] += raw.strip()
                current["end"] = end
                current["probs"].append(prob)
        if current:
            words.append({
                "text": current["text"],
                "start": round(current["start"], 3),
                "end": round(current["end"], 3),
                "confidence": round(max(0.0, min(1.0, sum(current["probs"]) / len(current["probs"]))), 3),
            })

    # Enforce monotonic non-overlapping times
    cleaned: list[dict[str, Any]] = []
    prev_end = 0.0
    for w in words:
        s = max(prev_end, float(w["start"]))
        e = max(s, float(w["end"]))
        if max_time is not None:
            if s >= max_time:
                break
            e = min(e, max_time)
        cleaned.append({
            "text": w["text"],
            "start": round(s, 3),
            "end": round(e, 3),
            "confidence": round(float(w.get("confidence", 1.0)), 3),
        })
        prev_end = cleaned[-1]["end"]
    return cleaned


def load_asr_word_timings(path: str, max_time: float | None = None) -> list[dict[str, Any]]:
    """Public helper returning [{text, start, end, confidence}] from an asr.json file."""
    data = json.load(open(path, encoding="utf-8"))
    return _extract_words_from_asr_dict(data, max_time=max_time)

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
    """Load timed words from either transcribe_cpp JSON (segments[]) or whisper.cpp -ojf JSON."""
    data = json.load(open(path, encoding="utf-8"))
    words: list[TimedWord] = []

    if isinstance(data.get("segments"), list) and data["segments"]:
        for seg in data["segments"]:
            if not isinstance(seg, dict):
                continue
            seg_text = str(seg.get("text") or "").strip()
            if not seg_text:
                continue
            seg_words = seg_text.split()
            if not seg_words:
                continue
            if "start" in seg and "end" in seg:
                s0 = float(seg["start"])
                s1 = float(seg["end"])
            else:
                s0 = float(seg.get("t0_ms", 0)) / 1000.0
                s1 = float(seg.get("t1_ms", 0)) / 1000.0
            span = max(0.05, s1 - s0)
            weights = [max(1, len(normalize(w))) for w in seg_words]
            total_w = float(sum(weights))
            cursor = s0
            for w, weight in zip(seg_words, weights):
                dur = span * (weight / total_w)
                words.append(TimedWord(w, round(cursor, 3), round(cursor + dur, 3)))
                cursor += dur
    else:
        tokens = [token for seg in data.get("transcription", []) for token in (seg.get("tokens") or [])]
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
        words = [w for w in words if w.start < max_time]
        words = [
            TimedWord(w.text, w.start, min(w.end, max_time)) for w in words
        ]
    return [word for word in words if word.text]


def _probe_audio_duration(audio_path: str) -> float | None:
    if not audio_path or not os.path.isfile(audio_path):
        return None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", audio_path],
            capture_output=True, text=True, check=True, timeout=15,
        ).stdout.strip()
        val = float(out)
        return val if val > 0 else None
    except Exception:
        return None


def _asr_max_end(asr_data: dict[str, Any]) -> float:
    max_t = 0.0
    for seg in (asr_data.get("segments") or []):
        if isinstance(seg, dict):
            try:
                e = float(seg.get("end") if "end" in seg else (seg.get("t1_ms", 0) / 1000.0))
                if e > max_t:
                    max_t = e
            except (TypeError, ValueError):
                pass
    for seg in (asr_data.get("transcription") or []):
        if isinstance(seg, dict):
            offs = seg.get("offsets") or {}
            try:
                e = float(offs.get("to", 0)) / 1000.0 if "to" in offs else float(seg.get("end", 0))
                if e > max_t:
                    max_t = e
            except (TypeError, ValueError):
                pass
    return max_t


def align_script_with_asr(
    audio_path: str,
    script_text: str,
    *,
    asr_json_path: str,
    language: str = "ar",
    force_transcribe: bool = False,
    use_vram_lock: bool = True,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Transcribe (or reuse cached asr.json) and align script_text into caption entries."""
    probed_vo_dur = _probe_audio_duration(audio_path)
    need_run = force_transcribe or not os.path.isfile(asr_json_path)
    cache_invalidated_reason: str | None = None
    if not need_run and os.path.isfile(audio_path):
        try:
            if os.path.getmtime(audio_path) > os.path.getmtime(asr_json_path) + 1.0:
                need_run = True
                cache_invalidated_reason = "vo_newer_than_cache"
        except OSError:
            need_run = True

    # F-16: Validate cached ASR coverage against true VO duration so truncated caches auto-invalidate.
    if not need_run and os.path.isfile(asr_json_path):
        try:
            cached = json.load(open(asr_json_path, encoding="utf-8"))
            cached_end = _asr_max_end(cached)
            cached_dur = float(cached.get("duration_sec") or 0.0)
            ref_dur = probed_vo_dur or cached_dur
            if ref_dur and ref_dur > 8.0 and (cached_end < ref_dur * 0.72 or (ref_dur - cached_end) > 8.0):
                need_run = True
                cache_invalidated_reason = (
                    f"truncated_asr_cache (covered {cached_end:.2f}s of {ref_dur:.2f}s VO)"
                )
        except Exception:
            need_run = True
            cache_invalidated_reason = "unreadable_asr_cache"

    if need_run:
        asr_data = transcribe_local_whisper(
            audio_path,
            language=language,
            out_json_path=asr_json_path,
            use_vram_lock=use_vram_lock,
            job_id=job_id,
        )
    else:
        asr_data = json.load(open(asr_json_path, encoding="utf-8"))

    audio_end = probed_vo_dur or (float(asr_data.get("duration_sec") or 0.0) or None)
    words_out = _extract_words_from_asr_dict(asr_data, max_time=audio_end)
    asr_data["words"] = words_out
    asr_end = _asr_max_end(asr_data)
    asr_warnings: list[str] = []
    if cache_invalidated_reason:
        asr_warnings.append(f"Auto-retranscribed: {cache_invalidated_reason}")
    if audio_end and audio_end > 8.0 and (asr_end < audio_end * 0.72 or (audio_end - asr_end) > 8.0):
        asr_warnings.append(
            f"ASR coverage incomplete: transcript ends at {asr_end:.2f}s vs VO {audio_end:.2f}s."
        )

    script_words = (script_text or "").split()
    asr_words = load_asr_words(asr_json_path, max_time=audio_end)
    captions: list[dict[str, Any]] = []
    if script_words and asr_words:
        times = align(script_words, asr_words)
        captions = build(script_words, times, audio_end=audio_end or (times[-1][1] if times else None))

    return {
        "asr": asr_data,
        "words": words_out,
        "asr_warnings": asr_warnings,
        "asr_path": asr_json_path,
        "asr_words_count": len(asr_words),
        "script_words_count": len(script_words),
        "captions": captions,
    }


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
