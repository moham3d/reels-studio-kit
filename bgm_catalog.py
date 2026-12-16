"""Machine-readable BGM library catalogue with automatic acoustic scanning & merge-safe persistence."""

from __future__ import annotations

import array
import difflib
import json
import math
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CATALOG_PATH = os.path.join(BASE_DIR, "catalog", "bgm-catalog.json")
BGM_DIR = os.path.join(BASE_DIR, "static", "bgm")
SFX_DIR = os.path.join(BASE_DIR, "viedit", "assets", "sfx")
SFX_CATALOG_PATH = os.path.join(BASE_DIR, "catalog", "sfx-catalog.json")
AUDIO_EXTS = (".mp3", ".wav", ".m4a", ".ogg")

PRESERVE_FIELDS = ("mood", "notes", "tags", "licence", "attribution")
_PIXABAY_NAME_RE = re.compile(r"^([a-zA-Z0-9_]+)-(.+)-(\d{5,8})\.[a-zA-Z0-9]+$")

_LOCK = threading.Lock()
_LAST_FINGERPRINT: Optional[Tuple[Tuple[str, int, int], ...]] = None
_SFX_LOCK = threading.Lock()
_LAST_SFX_FINGERPRINT: Optional[Tuple[Tuple[str, int, int], ...]] = None

HOW_MEASURED: Dict[str, str] = {
    "onsets_per_sec": "sharp energy rises (>4 dB in 10 ms) per second, first 14 s. Higher = more percussive.",
    "brightness": "zero crossings per second, first 14 s. Higher = more cymbals, snares, air.",
    "level_dbfs": "RMS of the first 14 s.",
    "end_level_pct": "level of the last 0.4 s as a percentage of the track's own mid level. 0 = fades to silence.",
    "loopable": "false for every track in this library: each one ends in a fade, so none loops seamlessly.",
    "t_hit": (
        "decoded with ffmpeg to mono downmix (-ac 1) at 22050 Hz s16; 20 ms RMS window, 10 ms hop; "
        "t_hit = centre of the window with maximum RMS (max-energy, not onset). Robust to window choice "
        "within +/-0.05 s for this library's stings (e.g. sweep-punchy-hit: 10 ms->1.97, 20 ms->1.99, "
        "50 ms->2.01). Per-channel or sample-peak measurements of panned stings can differ. "
        "Place at start_sec = reveal_sec - t_hit via place_sting (which trims long builds with offset_sec)."
    ),
    "audible_start": "first timestamp (seconds) rising above max(-48 dBFS, peak_dbfs - 30 dB) (stings).",
    "audible_end": "last timestamp (seconds) above max(-48 dBFS, peak_dbfs - 30 dB), trimming trailing silence (stings).",
    "peak_dbfs": "maximum 20 ms RMS level in dBFS (stings).",
    "suggested_volume": "VO-calibrated default mix volume for stings targeting ~-20 dBFS peak under -14 LUFS voiceover (clamped 0.15..0.32).",
    "peak_window": "loudest 20 s energy window {start_sec, end_sec, level_dbfs} in a bed (10 s step).",
    "quiet_window": "quietest 20 s energy window {start_sec, end_sec, level_dbfs} in a bed (10 s step).",
}

RULES: List[str] = [
    "Single bed vs multi-segment: set bgm_track for a single full-reel bed, OR set bgm_segments[] ([{track, start_sec, end_sec, offset_sec?, fade_in_sec?, fade_out_sec?, volume?}]) to mix multiple beds and timed stings across the reel timeline.",
    "Use kind=bed for full-reel bgm_track. Never use kind=sting as bgm_track: stings are short (<45 s) and would loop repeatedly. Stings ARE allowed inside bgm_segments[] when end_sec - start_sec <= track.duration_s.",
    "A bed or segment must be at least as long as its target window (end_sec - start_sec <= track.duration_s).",
    "Pick the bed by the story, not by the loudest option: lowest onsets_per_sec that still has movement, unless the reel is explicitly an action or disaster beat.",
    "Sting hit alignment: use place_sting (POST /reels/api/bgm/place-sting or MCP place_sting) or start_sec = reveal_sec - t_hit (with offset_sec trimming build when reveal_sec < t_hit or max_build_sec < t_hit) so the main hit lands exactly on the reveal.",
    "bgm_segments precedence & gaps: whenever bgm_segments is non-empty, it ALWAYS overrides bgm_track (which is ignored for mixing). Same-kind overlaps (bed-over-bed or sting-over-sting) and fades exceeding segment duration are rejected; stings MAY layer over beds, and gaps between beds play VO-only (silence).",
    "Licence check: tracks with licence=null have no verified licence metadata yet; verify or populate via PATCH /reels/api/bgm/{filename} (or update_bgm_metadata) before commercial publishing.",
    "duckDuringSpeech semantics: audioTrack.duckDuringSpeech is a global boolean for the single-track fallback (bgm_track); when bgm_segments is non-empty, segments are pre-mixed into work/brolls/vo_bgm.wav using each segment's volume/fade curves and duckDuringSpeech does not apply per-segment (set segment volume directly, e.g. 0.15-0.25 under VO).",
]

AUTOSCAN_SPEC: Dict[str, Any] = {
    "enabled": True,
    "trigger": "watch the library directory, rebuild on add, remove or replace",
    "fallback_interval_minutes": 60,
    "rebuild_fields": [
        "duration_s", "size_mb", "level_dbfs", "onsets_per_sec",
        "brightness", "end_level_pct", "loopable", "kind", "character",
        "t_hit", "audible_start", "audible_end", "peak_dbfs",
        "suggested_volume", "peak_window", "quiet_window",
    ],
    "preserve_fields": list(PRESERVE_FIELDS),
    "merge_key": "filename",
}

_SEED_TRACKS: List[Dict[str, Any]] = [
    {"filename": "Drifting-Choir-Heartbeat.mp3", "kind": "bed", "duration_s": 178.4, "size_mb": 3.8, "level_dbfs": -23.8, "onsets_per_sec": 2.79, "brightness": 566, "end_level_pct": 0, "loopable": False, "character": "sustained choir pad with a slow soft heartbeat"},
    {"filename": "pharaohs.wav", "kind": "bed", "duration_s": 175.5, "size_mb": 34.5, "level_dbfs": -22.1, "onsets_per_sec": 3.0, "brightness": 680, "end_level_pct": 3, "loopable": False, "character": "sparse, mid-bright, some movement"},
    {"filename": "Heartbeat-Pulse-.mp3", "kind": "bed", "duration_s": 180.5, "size_mb": 3.7, "level_dbfs": -27.0, "onsets_per_sec": 3.86, "brightness": 541, "end_level_pct": 0, "loopable": False, "character": "quiet pulse, low brightness"},
    {"filename": "Cinematic-Ancient-Temple-Remix-Take-1-1.mp3", "kind": "bed", "duration_s": 176.3, "size_mb": 3.9, "level_dbfs": -26.7, "onsets_per_sec": 4.36, "brightness": 940, "end_level_pct": 3, "loopable": False, "character": "cinematic, bright top end"},
    {"filename": "quite_duf.mp3", "kind": "bed", "duration_s": 161.9, "size_mb": 3.5, "level_dbfs": -26.4, "onsets_per_sec": 4.79, "brightness": 587, "end_level_pct": 0, "loopable": False, "character": "quiet frame drum"},
    {"filename": "Great-Pyramid-Mystery-.mp3", "kind": "bed", "duration_s": 168.1, "size_mb": 3.4, "level_dbfs": -24.9, "onsets_per_sec": 5.14, "brightness": 701, "end_level_pct": 1, "loopable": False, "character": "mid density, mystery register"},
    {"filename": "Rhythmic-Tension-Percussion.mp3", "kind": "bed", "duration_s": 175.2, "size_mb": 3.7, "level_dbfs": -20.9, "onsets_per_sec": 5.93, "brightness": 1006, "end_level_pct": 0, "loopable": False, "character": "loudest and brightest of the beds, percussion-led tension"},
    {"filename": "Calm-Minimal-Daf-Instrumental-.wav", "kind": "bed", "duration_s": 171.1, "size_mb": 33.7, "level_dbfs": -23.9, "onsets_per_sec": 6.0, "brightness": 594, "end_level_pct": 0, "loopable": False, "character": "minimal frame drum despite the name, busier than the calm beds"},
    {"filename": "Egypt.wav", "kind": "bed", "duration_s": 178.3, "size_mb": 35.1, "level_dbfs": -26.7, "onsets_per_sec": 6.71, "brightness": 998, "end_level_pct": 0, "loopable": False, "character": "busy and bright"},
    {"filename": "Solemn-Aftermath.mp3", "kind": "bed", "duration_s": 167.2, "size_mb": 3.6, "level_dbfs": -29.9, "onsets_per_sec": 7.14, "brightness": 528, "end_level_pct": 0, "loopable": False, "character": "quietest in level but busier than the calm beds"},
    {"filename": "Relentless-Frame-Drums.mp3", "kind": "bed", "duration_s": 168.1, "size_mb": 3.7, "level_dbfs": -21.8, "onsets_per_sec": 7.71, "brightness": 1140, "end_level_pct": 0, "loopable": False, "character": "dense frame drums, bright"},
    {"filename": "Catastrophic-Impact.mp3", "kind": "bed", "duration_s": 120.1, "size_mb": 2.5, "level_dbfs": -19.3, "onsets_per_sec": 11.21, "brightness": 348, "end_level_pct": 0, "loopable": False, "character": "impact-led, heavy"},
    {"filename": "Ominous-Percussion-Swell.mp3", "kind": "bed", "duration_s": 175.6, "size_mb": 3.8, "level_dbfs": -21.7, "onsets_per_sec": 12.71, "brightness": 597, "end_level_pct": 3, "loopable": False, "character": "densest of the beds, swelling percussion"},
    {"filename": "audioknap-destruction-647169.mp3", "kind": "sting", "duration_s": 30.1, "size_mb": 1.0, "level_dbfs": -10.0, "onsets_per_sec": 16.71, "brightness": 337, "end_level_pct": 6, "loopable": False, "character": "loudest item in the library, destruction hit"},
    {"filename": "hitslab-tension-suspense-mystery-629029.mp3", "kind": "sting", "duration_s": 28.4, "size_mb": 0.9, "level_dbfs": -12.6, "onsets_per_sec": 7.07, "brightness": 1605, "end_level_pct": 0, "loopable": False, "character": "very bright suspense sting"},
    {"filename": "audiocopper-stomp-percussion-logo-633003.mp3", "kind": "sting", "duration_s": 19.7, "size_mb": 0.6, "level_dbfs": -12.5, "onsets_per_sec": 13.86, "brightness": 737, "end_level_pct": 0, "loopable": False, "character": "stomp ident"},
    {"filename": "cloudsystem-get-out-thriller-horror-21s-642017.mp3", "kind": "sting", "duration_s": 21.9, "size_mb": 0.7, "level_dbfs": -14.3, "onsets_per_sec": 7.36, "brightness": 1414, "end_level_pct": 1, "loopable": False, "character": "thriller/horror sting"},
    {"filename": "loka_music-aggressive-hybrid-trailer-ident-635114.mp3", "kind": "sting", "duration_s": 25.1, "size_mb": 0.8, "level_dbfs": -16.2, "onsets_per_sec": 7.71, "brightness": 1508, "end_level_pct": 1, "loopable": False, "character": "aggressive trailer ident"},
    {"filename": "luminewave-true-evil-short-version-642815.mp3", "kind": "sting", "duration_s": 15.7, "size_mb": 0.5, "level_dbfs": -14.0, "onsets_per_sec": 8.5, "brightness": 998, "end_level_pct": 1, "loopable": False, "character": "short evil sting"},
    {"filename": "soundreality-boom-impact-645942.mp3", "kind": "sting", "duration_s": 8.0, "size_mb": 0.3, "level_dbfs": -21.3, "onsets_per_sec": 4.98, "brightness": 312, "end_level_pct": 1, "loopable": False, "character": "boom impact"},
    {"filename": "alex_kizenkov-panned-sweep-punchy-hit-642184.mp3", "kind": "sting", "duration_s": 8.6, "size_mb": 0.3, "level_dbfs": -24.8, "onsets_per_sec": 5.94, "brightness": 443, "end_level_pct": 0, "loopable": False, "character": "panned sweep hit"},
    {"filename": "alex_kizenkov-panned-reverbed-hit-642183.mp3", "kind": "sting", "duration_s": 6.8, "size_mb": 0.2, "level_dbfs": -23.7, "onsets_per_sec": 11.08, "brightness": 266, "end_level_pct": 0, "loopable": False, "character": "short reverbed hit"},
]


def _default_licence_fields(filename: str) -> Dict[str, Any]:
    m = _PIXABAY_NAME_RE.match(filename)
    if m:
        artist, _slug, pid = m.groups()
        return {
            "licence": "Pixabay Content License",
            "attribution": f"{artist} (Pixabay #{pid})",
        }
    return {"licence": None, "attribution": None}


def _normalize_track(entry: Dict[str, Any], fpath: Optional[str] = None) -> Dict[str, Any]:
    fname = str(entry["filename"])
    defaults = _default_licence_fields(fname)
    size_bytes = os.path.getsize(fpath) if fpath and os.path.isfile(fpath) else int(round(float(entry.get("size_mb") or 0) * 1024 * 1024))
    out: Dict[str, Any] = {
        "filename": fname,
        "name": os.path.splitext(fname)[0].replace("-", " ").replace("_", " ").title(),
        "kind": entry.get("kind") or ("sting" if float(entry.get("duration_s") or 0) < 45.0 else "bed"),
        "duration_s": round(float(entry.get("duration_s") or 0.0), 1),
        "size_mb": round(size_bytes / (1024 * 1024), 1),
        "size_kb": round(size_bytes / 1024, 1),
        "level_dbfs": round(float(entry.get("level_dbfs") or -30.0), 1),
        "onsets_per_sec": round(float(entry.get("onsets_per_sec") or 0.0), 2),
        "brightness": int(round(float(entry.get("brightness") or 0))),
        "end_level_pct": int(round(float(entry.get("end_level_pct") or 0))),
        "loopable": bool(entry.get("loopable", False)),
        "character": entry.get("character") or "",
        "mood": entry.get("mood", None),
        "notes": entry.get("notes", None),
        "tags": entry.get("tags", None),
        "licence": entry["licence"] if "licence" in entry else defaults["licence"],
        "attribution": entry["attribution"] if "attribution" in entry else defaults["attribution"],
        "url": f"/reels/bgm/{fname}",
    }
    if out["kind"] == "sting":
        for fk, digits in (("t_hit", 2), ("audible_start", 2), ("audible_end", 2), ("peak_dbfs", 1), ("suggested_volume", 2)):
            if entry.get(fk) is not None:
                out[fk] = round(float(entry[fk]), digits)
    else:
        for wk in ("peak_window", "quiet_window"):
            if isinstance(entry.get(wk), dict):
                out[wk] = entry[wk]
    if fpath and os.path.isfile(fpath):
        st = os.stat(fpath)
        out["_file_size"] = st.st_size
        out["_mtime_ns"] = int(st.st_mtime_ns)
    return out


def _suggested_sting_volume(peak_dbfs: float) -> float:
    """VO-calibrated default mix volume for a sting (targets ~-20 dBFS peak under -14 LUFS VO)."""
    raw = 10.0 ** ((-20.0 - peak_dbfs) / 20.0)
    return round(max(0.15, min(0.32, raw)), 2)


def _measure_short_envelope(samples: array.array, sr: int, duration_s: float, precision: int = 2) -> Dict[str, Any]:
    """Measure peak hit timing (t_hit), peak_dbfs, and audible bounds on a short clip."""
    n = len(samples)
    if n == 0:
        return {
            "t_hit": 0.0,
            "audible_start": 0.0,
            "audible_end": round(duration_s, precision),
            "peak_dbfs": -60.0,
            "suggested_volume": 0.45,
        }
    win = max(1, int(sr * 0.02))
    hop = max(1, int(sr * 0.01))
    env: List[Tuple[float, float]] = []
    if n <= win:
        rms = math.sqrt(sum(s * s for s in samples) / n) / 32768.0
        db = 20.0 * math.log10(max(rms, 1e-6))
        env.append((0.0, db))
    else:
        for i in range(0, n - win + 1, hop):
            seg = samples[i:i + win]
            rms = math.sqrt(sum(s * s for s in seg) / win) / 32768.0
            db = 20.0 * math.log10(max(rms, 1e-6))
            env.append((i / sr, db))
    peak_t, peak_db = max(env, key=lambda x: x[1])
    t_hit = min(duration_s, peak_t + (win / (2.0 * sr)))
    if peak_t == 0.0 and duration_s < 1.0:
        t_hit = 0.0
    thresh = max(-48.0, peak_db - 30.0)
    aud = [t for t, db in env if db >= thresh]
    aud_start = aud[0] if aud else 0.0
    aud_end = min(duration_s, (aud[-1] + (win / sr)) if aud else duration_s)
    return {
        "t_hit": round(max(0.0, t_hit), precision),
        "audible_start": round(max(0.0, aud_start), precision),
        "audible_end": round(max(aud_start, aud_end), precision),
        "peak_dbfs": round(peak_db, 1),
        "suggested_volume": _suggested_sting_volume(peak_db),
    }


def _measure_bed_windows(samples: array.array, sr: int, win_sec: int = 20, step_sec: int = 10) -> Dict[str, Any]:
    """Find loudest and quietest 20 s energy windows in a long bed track."""
    n = len(samples)
    win = win_sec * sr
    step = step_sec * sr
    if n < win or win <= 0:
        return {}
    stride = 8
    windows: List[Dict[str, Any]] = []
    for i in range(0, n - win + 1, step):
        seg = samples[i:i + win:stride]
        if not seg:
            continue
        rms = math.sqrt(sum(s * s for s in seg) / len(seg)) / 32768.0
        db = round(20.0 * math.log10(max(rms, 1e-6)), 1)
        windows.append({
            "start_sec": int(round(i / sr)),
            "end_sec": int(round((i + win) / sr)),
            "level_dbfs": db,
        })
    if not windows:
        return {}
    return {
        "peak_window": max(windows, key=lambda w: w["level_dbfs"]),
        "quiet_window": min(windows, key=lambda w: w["level_dbfs"]),
    }


def _auto_character(kind: str, onsets: float, brightness: int, level_dbfs: float) -> str:
    if kind == "sting":
        tone = "bright" if brightness >= 1000 else ("deep" if brightness <= 400 else "mid")
        return f"{tone} sting ({onsets:.1f} onsets/s, {level_dbfs:.1f} dBFS)"
    density = "sparse" if onsets < 4.0 else ("mid density" if onsets < 7.0 else "dense")
    tone = "bright" if brightness >= 900 else ("warm/low-bright" if brightness <= 580 else "mid-bright")
    return f"{density}, {tone} bed"


def measure_audio_file(fpath: str) -> Dict[str, Any]:
    """Measure acoustic characteristics of ``fpath`` using ffprobe + ffmpeg PCM."""
    fname = os.path.basename(fpath)
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"

    pr = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", fpath],
        capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL,
    )
    duration_s = 0.0
    try:
        duration_s = round(float((pr.stdout or "").strip() or 0.0), 1)
    except Exception:
        duration_s = 0.0

    sr = 22050
    proc = subprocess.run(
        [ffmpeg, "-v", "error", "-i", fpath, "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
        capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
    )
    samples = array.array("h")
    if proc.returncode == 0 and proc.stdout:
        usable = len(proc.stdout) - (len(proc.stdout) % 2)
        samples.frombytes(proc.stdout[:usable])

    n = len(samples)
    if duration_s <= 0 and n > 0:
        duration_s = round(n / sr, 1)

    head_n = min(n, 14 * sr)
    if head_n > 0:
        head = samples[:head_n]
        sq_sum = sum(s * s for s in head)
        rms = math.sqrt(sq_sum / head_n) / 32768.0
        level_dbfs = round(20.0 * math.log10(max(rms, 1e-6)), 1)

        # Zero crossings per second in first 14 s
        zc = 0
        prev = head[0]
        for s in head[1:]:
            if (prev < 0 <= s) or (prev >= 0 > s):
                zc += 1
            prev = s
        head_sec = max(head_n / sr, 0.1)
        brightness = int(round(zc / head_sec))

        # Onsets per second: >4 dB rise between consecutive 10 ms windows
        win = max(1, int(sr * 0.01))
        win_db: List[float] = []
        for i in range(0, head_n - win + 1, win):
            seg = head[i:i + win]
            wrms = math.sqrt(sum(s * s for s in seg) / win) / 32768.0
            win_db.append(20.0 * math.log10(max(wrms, 1e-6)))
        onsets = sum(1 for i in range(1, len(win_db)) if win_db[i] - win_db[i - 1] > 4.0)
        onsets_per_sec = round(onsets / head_sec, 2)
    else:
        level_dbfs, brightness, onsets_per_sec = -60.0, 0, 0.0

    # End level vs mid level
    end_n = min(n, int(0.4 * sr))
    if n > end_n and end_n > 0:
        mid_start = max(0, n // 2 - sr)
        mid_end = min(n, n // 2 + sr)
        mid_seg = samples[mid_start:mid_end]
        end_seg = samples[n - end_n:]
        mid_rms = math.sqrt(sum(s * s for s in mid_seg) / max(1, len(mid_seg)))
        end_rms = math.sqrt(sum(s * s for s in end_seg) / max(1, len(end_seg)))
        end_level_pct = int(round((end_rms / max(mid_rms, 1.0)) * 100.0))
    else:
        end_level_pct = 0

    kind = "sting" if duration_s < 45.0 else "bed"
    loopable = end_level_pct >= 15
    character = _auto_character(kind, onsets_per_sec, brightness, level_dbfs)

    extra: Dict[str, Any] = {}
    if kind == "sting":
        extra.update(_measure_short_envelope(samples, sr, duration_s, precision=2))
    else:
        extra.update(_measure_bed_windows(samples, sr))

    return _normalize_track({
        "filename": fname,
        "kind": kind,
        "duration_s": duration_s,
        "level_dbfs": level_dbfs,
        "onsets_per_sec": onsets_per_sec,
        "brightness": brightness,
        "end_level_pct": end_level_pct,
        "loopable": loopable,
        "character": character,
        **extra,
    }, fpath=fpath)


def _dir_fingerprint() -> Tuple[Tuple[str, int, int], ...]:
    os.makedirs(BGM_DIR, exist_ok=True)
    items: List[Tuple[str, int, int]] = []
    for fname in sorted(os.listdir(BGM_DIR)):
        if fname.lower().endswith(AUDIO_EXTS):
            fpath = os.path.join(BGM_DIR, fname)
            if os.path.isfile(fpath):
                st = os.stat(fpath)
                items.append((fname, st.st_size, int(st.st_mtime_ns)))
    return tuple(items)


def _load_existing_catalog() -> Dict[str, Any]:
    if os.path.isfile(CATALOG_PATH):
        try:
            with open(CATALOG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("tracks"), list):
                return data
        except Exception:
            pass
    return {
        "version": 2,
        "library": "reel-studio BGM library",
        "generated_on": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "autoscan": AUTOSCAN_SPEC,
        "how_measured": HOW_MEASURED,
        "rules": RULES,
        "tracks": [_normalize_track(t) for t in _SEED_TRACKS],
    }


def _write_catalog(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(CATALOG_PATH), exist_ok=True)
    tmp_path = f"{CATALOG_PATH}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, CATALOG_PATH)


def sync_catalog(force: bool = False) -> Dict[str, Any]:
    """Ensure catalog/bgm-catalog.json matches static/bgm/, preserving human-authored fields."""
    global _LAST_FINGERPRINT
    with _LOCK:
        fp = _dir_fingerprint()
        if not force and _LAST_FINGERPRINT == fp and os.path.isfile(CATALOG_PATH):
            return _load_existing_catalog()

        existing = _load_existing_catalog()
        by_name: Dict[str, Dict[str, Any]] = {
            str(t.get("filename")): t
            for t in (existing.get("tracks") or [])
            if isinstance(t, dict) and t.get("filename")
        }
        seed_by_name: Dict[str, Dict[str, Any]] = {t["filename"]: t for t in _SEED_TRACKS}

        merged_tracks: List[Dict[str, Any]] = []
        changed = not os.path.isfile(CATALOG_PATH)

        for fname, fsize, mtime_ns in fp:
            fpath = os.path.join(BGM_DIR, fname)
            prev = by_name.get(fname)
            has_timing = (
                bool(prev)
                and (
                    (prev.get("kind") == "sting" and prev.get("t_hit") is not None and prev.get("audible_end") is not None)
                    or (prev.get("kind") == "bed" and isinstance(prev.get("peak_window"), dict))
                )
            )
            if prev and prev.get("_file_size") == fsize and prev.get("_mtime_ns") == mtime_ns:
                if has_timing:
                    merged_tracks.append(_normalize_track(prev, fpath=fpath))
                    continue
                # Backfill only missing timing/energy fields without altering existing measurements
                measured = measure_audio_file(fpath)
                enriched = dict(prev)
                for tk in ("t_hit", "audible_start", "audible_end", "peak_dbfs", "suggested_volume", "peak_window", "quiet_window"):
                    if tk in measured and enriched.get(tk) is None:
                        enriched[tk] = measured[tk]
                merged_tracks.append(_normalize_track(enriched, fpath=fpath))
                changed = True
                continue

            if prev and has_timing and prev.get("filename") in seed_by_name and "_file_size" not in prev:
                # First-time stamp of seeded track on disk
                merged = _normalize_track(prev, fpath=fpath)
                merged_tracks.append(merged)
                changed = True
                continue

            measured = measure_audio_file(fpath)
            if prev:
                for k in PRESERVE_FIELDS:
                    if k in prev:
                        measured[k] = prev[k]
                if prev.get("character") and prev.get("filename") in seed_by_name:
                    measured["character"] = prev["character"]
            merged_tracks.append(measured)
            changed = True

        if len(merged_tracks) != len(by_name):
            changed = True

        out = {
            "version": 2,
            "library": "reel-studio BGM library",
            "generated_on": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "autoscan": AUTOSCAN_SPEC,
            "how_measured": HOW_MEASURED,
            "rules": RULES,
            "tracks": merged_tracks,
        }
        if changed or force:
            _write_catalog(out)
        _LAST_FINGERPRINT = fp
        return out


def public_catalog(force: bool = False) -> Dict[str, Any]:
    """Return the API-ready BGM catalog (stripping internal stat keys)."""
    cat = sync_catalog(force=force)
    clean_tracks = [
        {k: v for k, v in t.items() if not k.startswith("_")}
        for t in (cat.get("tracks") or [])
    ]
    return {
        "version": cat.get("version", 2),
        "library": cat.get("library", "reel-studio BGM library"),
        "generated_on": cat.get("generated_on"),
        "how_measured": cat.get("how_measured", HOW_MEASURED),
        "rules": cat.get("rules", RULES),
        "tracks": clean_tracks,
    }


def get_track(filename: str) -> Optional[Dict[str, Any]]:
    """Return a single track record by exact filename, or None."""
    cat = sync_catalog()
    for t in cat.get("tracks") or []:
        if t.get("filename") == filename:
            return {k: v for k, v in t.items() if not k.startswith("_")}
    return None


def validate_bgm_track(value: Any) -> str:
    """Validate bgm_track on write: must be '' or an exact kind='bed' filename."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"bgm_track must be a single filename string, got {type(value).__name__}.")
    raw = value.strip()
    if not raw:
        return ""
    cat = sync_catalog()
    tracks = cat.get("tracks") or []
    by_name = {t["filename"]: t for t in tracks}
    if raw not in by_name:
        beds = [t["filename"] for t in tracks if t.get("kind") == "bed"]
        close = difflib.get_close_matches(raw, list(by_name.keys()), n=3, cutoff=0.4)
        hint = f" Did you mean: {', '.join(close)}?" if close else f" Available beds: {', '.join(beds[:5])}..."
        raise ValueError(f"Unknown bgm_track '{raw}'. Must match a track in GET /reels/api/bgm.{hint}")
    track = by_name[raw]
    if track.get("kind") != "bed":
        raise ValueError(
            f"bgm_track '{raw}' is kind='{track.get('kind')}' ({track.get('duration_s')}s) and cannot be used as a reel bed. "
            "Choose a track with kind='bed'."
        )
    return raw


def validate_bgm_segments(value: Any) -> List[Dict[str, Any]]:
    """Validate bgm_segments[] list against catalog/bgm-catalog.json."""
    if value is None or value == []:
        return []
    if not isinstance(value, list):
        raise ValueError(f"bgm_segments must be a list of segment objects, got {type(value).__name__}.")
    cat = sync_catalog()
    tracks = cat.get("tracks") or []
    by_name = {t["filename"]: t for t in tracks}
    normalized: List[Dict[str, Any]] = []
    for idx, seg in enumerate(value):
        if not isinstance(seg, dict):
            raise ValueError(f"bgm_segments[{idx}] must be an object.")
        track_name = str(seg.get("track") or "").strip()
        if not track_name or track_name not in by_name:
            close = difflib.get_close_matches(track_name, list(by_name.keys()), n=3, cutoff=0.4) if track_name else []
            hint = f" Did you mean: {', '.join(close)}?" if close else ""
            raise ValueError(f"bgm_segments[{idx}].track '{track_name}' not found in GET /reels/api/bgm.{hint}")
        tinfo = by_name[track_name]
        try:
            start_sec = float(seg.get("start_sec", 0.0))
            end_sec = float(seg["end_sec"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"bgm_segments[{idx}] requires numeric start_sec and end_sec: {exc}") from exc
        if start_sec < 0 or end_sec <= start_sec:
            raise ValueError(f"bgm_segments[{idx}] must satisfy 0 <= start_sec < end_sec (got {start_sec}..{end_sec}).")
        seg_dur = end_sec - start_sec
        tdur = float(tinfo.get("duration_s") or 0.0)
        offset_sec = max(0.0, float(seg.get("offset_sec") or 0.0))
        if tdur > 0 and offset_sec + seg_dur > tdur + 0.5:
            raise ValueError(
                f"bgm_segments[{idx}] ({track_name}, duration={tdur:.1f}s) is too short for "
                f"offset_sec={offset_sec:.1f}s + window={seg_dur:.1f}s."
            )
        fade_in = max(0.0, float(seg.get("fade_in_sec", 0.5)))
        fade_out = max(0.0, float(seg.get("fade_out_sec", 0.8)))
        if fade_in > seg_dur + 1e-6 or fade_out > seg_dur + 1e-6 or (fade_in + fade_out) > seg_dur + 1e-6:
            raise ValueError(
                f"bgm_segments[{idx}] fade durations (fade_in_sec={fade_in:.2f}s, fade_out_sec={fade_out:.2f}s) "
                f"exceed segment duration ({seg_dur:.2f}s)."
            )
        if "volume_db" in seg and seg.get("volume") is None:
            vol = round(10.0 ** (float(seg["volume_db"]) / 20.0), 4)
        else:
            vol = float(seg.get("volume", 0.22))
        vol = max(0.0, min(1.5, vol))
        normalized.append({
            "track": track_name,
            "kind": tinfo.get("kind", "bed"),
            "start_sec": round(start_sec, 3),
            "end_sec": round(end_sec, 3),
            "offset_sec": round(offset_sec, 3),
            "fade_in_sec": round(fade_in, 3),
            "fade_out_sec": round(fade_out, 3),
            "volume": round(vol, 4),
        })
    # Reject overlapping segments of the same kind (bed over bed, sting over sting).
    # Stings are allowed to layer over beds; gaps between beds mean VO-only / silence.
    for kind in ("bed", "sting"):
        kind_segs = sorted(
            [(i, s) for i, s in enumerate(normalized) if s.get("kind") == kind],
            key=lambda pair: (pair[1]["start_sec"], pair[1]["end_sec"]),
        )
        for j in range(1, len(kind_segs)):
            pi, prev_s = kind_segs[j - 1]
            ci, cur_s = kind_segs[j]
            if prev_s["end_sec"] > cur_s["start_sec"] + 1e-6:
                raise ValueError(
                    f"Overlapping {kind} bgm_segments: bgm_segments[{pi}] ({prev_s['track']} "
                    f"{prev_s['start_sec']}..{prev_s['end_sec']}s) overlaps bgm_segments[{ci}] "
                    f"({cur_s['track']} {cur_s['start_sec']}..{cur_s['end_sec']}s)."
                )
    return normalized


def update_track_metadata(filename: str, updates: Dict[str, Any]) -> Dict[str, Any]:
    """Update human-authored fields (mood, notes, tags, licence, attribution) on a track."""
    sync_catalog()
    with _LOCK:
        cat = _load_existing_catalog()
        found = None
        for t in cat.get("tracks") or []:
            if t.get("filename") == filename:
                for k in PRESERVE_FIELDS:
                    if k in updates:
                        t[k] = updates[k]
                found = {k: v for k, v in t.items() if not k.startswith("_")}
                break
        if found is None:
            raise FileNotFoundError(f"BGM track not found: {filename}")
        _write_catalog(cat)
        return found


def place_sting(
    sting: str,
    reveal_sec: float,
    max_build_sec: Optional[float] = None,
    tail_sec: Optional[float] = None,
    volume: Optional[float] = None,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.4,
) -> Dict[str, Any]:
    """Compute a ready bgm_segments entry so a sting's measured t_hit lands on reveal_sec."""
    query = str(sting or "").strip()
    if not query:
        raise ValueError("sting is required (filename or unique substring from list_bgm).")
    reveal = float(reveal_sec)
    if reveal < 0:
        raise ValueError(f"reveal_sec must be >= 0 (got {reveal}).")
    if max_build_sec is not None and float(max_build_sec) < 0:
        raise ValueError(f"max_build_sec must be >= 0 (got {max_build_sec}).")
    if tail_sec is not None and float(tail_sec) < 0:
        raise ValueError(f"tail_sec must be >= 0 (got {tail_sec}).")

    cat = public_catalog()
    tracks = cat.get("tracks") or []
    stings = [t for t in tracks if t.get("kind") == "sting"]
    q_low = query.lower()

    matches = [t for t in tracks if t["filename"] == query]
    if not matches:
        matches = [t for t in stings if os.path.splitext(t["filename"])[0].lower() == q_low]
    if not matches:
        matches = [
            t for t in stings
            if q_low in t["filename"].lower() or q_low in str(t.get("name") or "").lower()
        ]
    if len(matches) != 1:
        avail = [t["filename"] for t in (matches or stings)]
        kind_msg = "Unknown" if not matches else "Ambiguous"
        raise ValueError(f"{kind_msg} sting {query!r}. Candidates: {', '.join(avail)}")

    t = matches[0]
    if t.get("kind") != "sting":
        raise ValueError(f"Track '{t['filename']}' is kind='{t.get('kind')}', expected kind='sting'.")

    t_hit = float(t.get("t_hit") or 0.0)
    duration_s = float(t.get("duration_s") or 0.0)
    audible_end = float(t.get("audible_end") if t.get("audible_end") is not None else duration_s)

    build = t_hit
    offset = 0.0
    allowed = reveal if max_build_sec is None else min(float(max_build_sec), reveal)
    if build > allowed:
        offset = round(build - allowed, 2)
        build = allowed
    start_sec = round(max(0.0, reveal - build), 2)
    audible_tail = max(0.0, audible_end - t_hit)
    keep_tail = audible_tail if tail_sec is None else min(float(tail_sec), audible_tail)
    end_sec = round(reveal + keep_tail, 2)
    if end_sec <= start_sec:
        end_sec = round(min(start_sec + max(0.2, duration_s - offset), start_sec + 0.5), 2)

    vol = float(volume) if volume is not None else float(t.get("suggested_volume") or 0.35)
    vol = round(max(0.0, min(1.5, vol)), 4)

    segment = {
        "track": t["filename"],
        "start_sec": start_sec,
        "end_sec": end_sec,
        "offset_sec": offset,
        "fade_in_sec": round(max(0.0, float(fade_in_sec)), 3),
        "fade_out_sec": round(max(0.0, float(fade_out_sec)), 3),
        "volume": vol,
    }
    return {
        "segment": segment,
        "hit_at_sec": round(reveal, 2),
        "t_hit": round(t_hit, 2),
        "build_sec": round(build, 2),
        "tail_sec": round(keep_tail, 2),
        "offset_sec": offset,
        "track": {
            "filename": t["filename"],
            "name": t.get("name"),
            "duration_s": duration_s,
            "t_hit": t.get("t_hit"),
            "audible_start": t.get("audible_start"),
            "audible_end": t.get("audible_end"),
            "suggested_volume": t.get("suggested_volume"),
            "mood": t.get("mood"),
            "notes": t.get("notes"),
        },
    }


def _sfx_dir_fingerprint() -> Tuple[Tuple[str, int, int], ...]:
    if not os.path.isdir(SFX_DIR):
        return ()
    items: List[Tuple[str, int, int]] = []
    for fname in sorted(os.listdir(SFX_DIR)):
        if fname.lower().endswith(AUDIO_EXTS):
            fpath = os.path.join(SFX_DIR, fname)
            if os.path.isfile(fpath):
                st = os.stat(fpath)
                items.append((fname, st.st_size, int(st.st_mtime_ns)))
    return tuple(items)


def _measure_sfx_file(fpath: str) -> Dict[str, Any]:
    fname = os.path.basename(fpath)
    stem = os.path.splitext(fname)[0]
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"

    pr = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", fpath],
        capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
    )
    duration_s = 0.0
    try:
        duration_s = round(float((pr.stdout or "").strip() or 0.0), 3)
    except Exception:
        duration_s = 0.0

    sr = 22050
    proc = subprocess.run(
        [ffmpeg, "-v", "error", "-i", fpath, "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
        capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
    )
    samples = array.array("h")
    if proc.returncode == 0 and proc.stdout:
        usable = len(proc.stdout) - (len(proc.stdout) % 2)
        samples.frombytes(proc.stdout[:usable])

    n = len(samples)
    if duration_s <= 0 and n > 0:
        duration_s = round(n / sr, 3)

    if n > 0:
        rms = math.sqrt(sum(s * s for s in samples) / n) / 32768.0
        level_dbfs = round(20.0 * math.log10(max(rms, 1e-6)), 1)
        zc = 0
        prev = samples[0]
        for s in samples[1:]:
            if (prev < 0 <= s) or (prev >= 0 > s):
                zc += 1
            prev = s
        brightness = int(round(zc / max(n / sr, 0.01)))
    else:
        level_dbfs, brightness = -60.0, 0

    env = _measure_short_envelope(samples, sr, duration_s, precision=3)
    st = os.stat(fpath)
    return {
        "id": stem,
        "filename": fname,
        "duration_s": round(duration_s, 3),
        "size_kb": round(st.st_size / 1024.0, 1),
        "level_dbfs": level_dbfs,
        "peak_dbfs": env["peak_dbfs"],
        "t_hit": env["t_hit"],
        "audible_start": env["audible_start"],
        "audible_end": env["audible_end"],
        "brightness": brightness,
        "url": f"/reels/sfx/{fname}",
        "_file_size": st.st_size,
        "_mtime_ns": int(st.st_mtime_ns),
    }


def sfx_catalog(force: bool = False) -> Dict[str, Any]:
    """Return the measured bundled SFX catalog (cached in catalog/sfx-catalog.json)."""
    global _LAST_SFX_FINGERPRINT
    with _SFX_LOCK:
        fp = _sfx_dir_fingerprint()
        if not force and _LAST_SFX_FINGERPRINT == fp and os.path.isfile(SFX_CATALOG_PATH):
            try:
                with open(SFX_CATALOG_PATH, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                return {
                    **cached,
                    "sfx": [{k: v for k, v in x.items() if not k.startswith("_")} for x in cached.get("sfx", [])],
                }
            except Exception:
                pass

        existing_by_name: Dict[str, Dict[str, Any]] = {}
        if os.path.isfile(SFX_CATALOG_PATH):
            try:
                with open(SFX_CATALOG_PATH, "r", encoding="utf-8") as f:
                    old = json.load(f)
                for item in old.get("sfx") or []:
                    if isinstance(item, dict) and item.get("filename"):
                        existing_by_name[item["filename"]] = item
            except Exception:
                pass

        items: List[Dict[str, Any]] = []
        changed = not os.path.isfile(SFX_CATALOG_PATH)
        for fname, fsize, mtime_ns in fp:
            prev = existing_by_name.get(fname)
            if (
                not force
                and prev
                and prev.get("_file_size") == fsize
                and prev.get("_mtime_ns") == mtime_ns
                and prev.get("t_hit") is not None
            ):
                items.append(prev)
                continue
            items.append(_measure_sfx_file(os.path.join(SFX_DIR, fname)))
            changed = True

        if len(items) != len(existing_by_name):
            changed = True

        full = {
            "version": 1,
            "library": "reel-studio bundled SFX library",
            "generated_on": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "how_measured": {
                "t_hit": (
                    "decoded with ffmpeg to mono downmix (-ac 1) at 22050 Hz s16; 20 ms RMS window, 10 ms hop; "
                    "t_hit = centre of the window with maximum RMS (max-energy, not onset). "
                    "Place in edit_plan.sfx[] at atSec = max(0, reveal_sec - t_hit)."
                ),
                "audible_start": "first timestamp (seconds) rising above max(-48 dBFS, peak_dbfs - 30 dB).",
                "audible_end": "last timestamp (seconds) above max(-48 dBFS, peak_dbfs - 30 dB).",
                "level_dbfs": "full-clip RMS in dBFS.",
                "peak_dbfs": "maximum 20 ms RMS in dBFS.",
                "brightness": "zero crossings per second.",
            },
            "placement_rule": "Use id (e.g. 'whoosh-in') in edit_plan.sfx[] as {asset: id, atSec: max(0, reveal_sec - t_hit), volume: 0.35}. Download raw WAV via url (/reels/sfx/<filename>).",
            "count": len(items),
            "sfx": items,
        }
        if changed or force:
            os.makedirs(os.path.dirname(SFX_CATALOG_PATH), exist_ok=True)
            tmp = f"{SFX_CATALOG_PATH}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(full, f, indent=2, ensure_ascii=False)
            os.replace(tmp, SFX_CATALOG_PATH)
        _LAST_SFX_FINGERPRINT = fp
        return {
            **full,
            "sfx": [{k: v for k, v in x.items() if not k.startswith("_")} for x in items],
        }


def get_sfx_file_path(file_name: str) -> Optional[str]:
    """Resolve a bundled SFX filename or id (e.g. 'whoosh-in' or 'whoosh-in.wav') safely."""
    safe = os.path.basename(str(file_name or "").strip())
    if not safe or not os.path.isdir(SFX_DIR):
        return None
    direct = os.path.join(SFX_DIR, safe)
    if os.path.isfile(direct) and safe.lower().endswith(AUDIO_EXTS):
        return direct
    for ext in AUDIO_EXTS:
        cand = os.path.join(SFX_DIR, f"{safe}{ext}")
        if os.path.isfile(cand):
            return cand
    return None
