"""Deterministic edit-plan builder for the simple script/VO/thumbnail pipeline.

The goal is to remove the need for an agent to hand-author edit_plan.json:
given a script, a voiceover, and the reel's style presets, build a complete
plan with full-timeline vertical procedural scenes + synced captions.

Visuals come from Stickman-Studio (parchment_ink for paper-3d-motion,
s12_cinematic_noir for flow-cinematic). Scene templates are selected from the
script text through the existing semantic snippet catalog, so the result is
content-aware without any manual drawing or external image generation.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple

import snippet_catalog
import stickman_bridge

TIMED_BEAT_RE = re.compile(
    r"\[\s*(\d+):(\d+(?:\.\d+)?)\s*-\s*(\d+):(\d+(?:\.\d+)?)\s*\|\s*([^\]]*)\]\s*(.+)"
)
METADATA_LINE_RE = re.compile(
    r"^(slug|format|voice|word count|title|description|hashtags|timed beats|"
    r"المصدر|المصادر|مصدر|sources?|source)\s*:",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)

FALLBACK_TEMPLATES = [
    "HOOK_QUESTION",
    "READING_DISCOVERY",
    "CONFLICT_DEBATE",
    "EUREKA_CLARITY",
    "PROGRESS_JOURNEY",
    "CELEBRATION_VICTORY",
]

CTA_RE = re.compile(
    r"لايك|شير|سبسكرايب|اشترك|تابع|كومنت|follow|subscribe|comment|like",
    re.IGNORECASE,
)

STICKMAN_STYLE_BY_THEME = {
    "paper-3d-motion": "parchment_ink",
    "flow-cinematic": "s12_cinematic_noir",
}

DEFAULT_CAPTION_STYLE = {
    "font": "tajawal",
    "preset": "editorial",
    "animation": "pop",
    "position": "bottom",
    "fontSize": 48,
    "textColor": "#1F1812",
    "highlightColor": "#8B3A2B",
    "strokeColor": "#EADBC0",
    "strokeWidth": 0,
}


def _lead_in_sec(audio_timing: Dict[str, Any]) -> float:
    """The Viedit VO file is padded by 150 ms; keep captions on that timeline."""
    phrases = audio_timing.get("speech_phrases") or []
    if phrases:
        try:
            return max(0.0, float(phrases[0].get("startSec") or 0.0))
        except Exception:
            pass
    return 0.15


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _split_caption_text(text: str, max_len: int = 92) -> List[str]:
    """Split a narration line into readable caption-sized chunks."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        return []
    if len(text) <= max_len:
        return [text]

    # Prefer clause boundaries; fall back to word boundaries for long chunks.
    parts = re.split(r"(?<=[.!?؟،])\s+|\s+\.\.\.\s+", text)
    chunks: List[str] = []
    current = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        candidate = f"{current} {part}".strip() if current else part
        if len(candidate) <= max_len:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(part) <= max_len:
            current = part
            continue
        words = part.split()
        line = ""
        for word in words:
            candidate = f"{line} {word}".strip() if line else word
            if len(candidate) <= max_len:
                line = candidate
            else:
                if line:
                    chunks.append(line)
                line = word
        current = line
    if current:
        chunks.append(current)
    return chunks


def parse_timed_beats(script_text: str) -> List[Dict[str, Any]]:
    """Parse `[m:ss-m:ss | LABEL] text` lines, preserving their measured times."""
    beats: List[Dict[str, Any]] = []
    for line in str(script_text or "").splitlines():
        match = TIMED_BEAT_RE.search(line)
        if not match:
            continue
        start = int(match.group(1)) * 60 + float(match.group(2))
        end = int(match.group(3)) * 60 + float(match.group(4))
        label = match.group(5).strip()
        text = match.group(6).strip()
        if end <= start or not text:
            continue
        beats.append({"startSec": start, "endSec": end, "label": label, "text": text})
    return beats


def parse_narration_lines(script_text: str) -> List[str]:
    """Extract narration lines from the common script formats used in the app."""
    if parse_timed_beats(script_text):
        return []

    lines: List[str] = []
    for raw in str(script_text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if METADATA_LINE_RE.match(line):
            continue
        if line.startswith("#") or line.startswith("["):
            continue
        if URL_RE.search(line):
            continue
        if line.upper().startswith(("SLUG:", "FORMAT:", "VOICE:", "TITLE:")):
            continue
        # Drop source/citation lines that are mostly Latin text or links.
        latin = sum(1 for ch in line if "A" <= ch <= "z")
        arabic = sum(1 for ch in line if "؀" <= ch <= "ۿ")
        if latin > 0 and arabic == 0:
            continue
        if len(line) < 12:
            continue
        lines.append(line)
    return lines


def _caption_chunks_from_texts(texts: List[str]) -> List[str]:
    chunks: List[str] = []
    for text in texts:
        chunks.extend(_split_caption_text(text))
    return chunks


def _snap_to_phrase(value: float, phrases: List[Dict[str, Any]], tolerance: float = 0.45) -> float:
    best = value
    best_delta = tolerance
    for phrase in phrases:
        for key in ("startSec", "endSec"):
            try:
                candidate = float(phrase.get(key) or 0.0)
            except Exception:
                continue
            delta = abs(candidate - value)
            if delta <= best_delta:
                best = candidate
                best_delta = delta
    return best


def _fit_caption_text(text: str, duration: float) -> str:
    """Shorten a caption so it can be read inside its on-screen window.

    Mirrors viedit's readability formula (15 non-space chars/sec + 400 ms pad,
    with a 25% tolerance) so auto-built plans pass the deterministic review.
    """
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text or duration <= 0:
        return text
    non_space = len(re.sub(r"\s", "", text))
    min_needed = max(0.8, non_space / 15.0 + 0.4)
    if duration >= min_needed * 0.75:
        return text
    max_chars = max(10, int((duration / 0.75 - 0.4) * 15.0))
    if non_space <= max_chars:
        return text
    # Trim at the last word boundary that fits (reserve one char for the ellipsis).
    words = text.split()
    kept: List[str] = []
    used = 0
    for word in words:
        word_len = len(word)
        addition = word_len + (1 if kept else 0)
        if used + addition > max_chars - 1:
            break
        kept.append(word)
        used += addition
    if not kept:
        return text[: max(1, max_chars - 1)].rstrip() + "…"
    return " ".join(kept).rstrip("،,.!?؛;:") + "…"


def build_captions(
    script_text: str,
    audio_timing: Dict[str, Any],
    *,
    rtl: bool = True,
) -> List[Dict[str, Any]]:
    duration = float(audio_timing.get("duration_sec") or 0.0)
    lead_in = _lead_in_sec(audio_timing)
    phrases = audio_timing.get("speech_phrases") or []
    beats = parse_timed_beats(script_text)

    captions: List[Dict[str, Any]] = []
    if beats:
        for beat in beats:
            start = beat["startSec"] + lead_in
            end = beat["endSec"] + lead_in
            if start >= duration:
                continue
            end = min(end, max(start + 0.4, duration - 0.05))
            chunks = _split_caption_text(beat["text"])
            if not chunks:
                continue
            total_chars = sum(max(1, len(c)) for c in chunks)
            cursor = start
            for index, chunk in enumerate(chunks):
                share = max(1, len(chunk)) / total_chars
                chunk_end = end if index == len(chunks) - 1 else cursor + (end - start) * share
                chunk_end = max(cursor + 0.35, chunk_end)
                if chunk_end > end:
                    chunk_end = end
                captions.append({
                    "startSec": round(cursor, 2),
                    "endSec": round(chunk_end, 2),
                    "text": chunk,
                    "rtl": rtl,
                })
                cursor = chunk_end
    else:
        chunks = _caption_chunks_from_texts(parse_narration_lines(script_text))
        if not chunks:
            return []
        speech_start = float(audio_timing.get("speech_start_sec") or lead_in or 0.0)
        speech_end = float(audio_timing.get("speech_end_sec") or duration or speech_start)
        speech_end = max(speech_start + 1.0, min(speech_end, duration - 0.05))
        total_chars = sum(max(1, len(c)) for c in chunks)
        cursor = speech_start
        for index, chunk in enumerate(chunks):
            share = max(1, len(chunk)) / total_chars
            target_end = cursor + (speech_end - speech_start) * share
            if index < len(chunks) - 1:
                target_end = _snap_to_phrase(target_end, phrases)
            target_end = _clamp(target_end, cursor + 0.55, speech_end)
            captions.append({
                "startSec": round(cursor, 2),
                "endSec": round(target_end, 2),
                "text": chunk,
                "rtl": rtl,
            })
            cursor = target_end

    # Keep captions ordered and within the render duration.
    cleaned: List[Dict[str, Any]] = []
    previous_end = 0.0
    for cap in captions:
        start = max(previous_end, float(cap["startSec"]))
        end = min(duration - 0.02, float(cap["endSec"]))
        if end <= start + 0.12:
            continue
        cleaned.append({
            "startSec": round(start, 2),
            "endSec": round(end, 2),
            "text": _fit_caption_text(cap["text"], end - start),
            "rtl": bool(cap.get("rtl", True)),
        })
        previous_end = end
    return cleaned


def _default_scene_count(duration: float) -> int:
    if duration <= 12.0:
        return 2
    count = int(round(duration / 14.0))
    count = max(2, min(6, count))
    if duration >= 20.0:
        count = max(3, count)
    return count


def build_scene_sections(
    duration: float,
    captions: List[Dict[str, Any]],
    *,
    scene_count: Optional[int] = None,
) -> List[Dict[str, Any]]:
    count = int(scene_count or _default_scene_count(duration))
    count = max(1, min(8, count))
    if duration <= 0:
        return []
    if count == 1:
        text = " ".join(c["text"] for c in captions[:3])
        return [{"startSec": 0.0, "endSec": round(duration, 2), "text": text}]

    boundaries = [0.0]
    for i in range(1, count):
        target = duration * i / count
        # Snap to the nearest caption boundary to avoid cutting mid-sentence.
        best = target
        best_delta = duration / count * 0.32
        for cap in captions:
            for key in ("startSec", "endSec"):
                candidate = float(cap.get(key) or 0.0)
                delta = abs(candidate - target)
                if delta < best_delta:
                    best = candidate
                    best_delta = delta
        boundaries.append(best)
    boundaries.append(duration)

    sections: List[Dict[str, Any]] = []
    for i in range(count):
        start = _clamp(boundaries[i], 0.0, duration)
        end = _clamp(boundaries[i + 1], start + 0.5, duration)
        texts = [
            c["text"] for c in captions
            if float(c["endSec"]) > start and float(c["startSec"]) < end
        ]
        sections.append({
            "startSec": round(start, 2),
            "endSec": round(end, 2),
            "text": " ".join(texts).strip(),
        })
    return sections


def match_stickman_template(text: str, position: int, aspect: str) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if text:
        try:
            result = snippet_catalog.search_snippets(
                q=text[:260],
                library="stickman_studio",
                aspect=aspect,
                limit=3,
            )
            for item in result.get("results") or []:
                snippet = snippet_catalog.get_snippet(item.get("id") or "")
                props = (snippet or {}).get("defaultProps") or {}
                template_key = str(props.get("template_key") or "").strip().upper()
                if template_key:
                    return template_key
        except Exception:
            pass
    index = min(len(FALLBACK_TEMPLATES) - 1, max(0, position))
    return FALLBACK_TEMPLATES[index]


def _probe_video_duration(path: str) -> float:
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    try:
        out = subprocess.check_output(
            [
                ffprobe, "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", path,
            ],
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
        return float(out.decode("utf-8", "replace").strip() or 0.0)
    except Exception:
        return 0.0


def build_ken_burns_bg_clip(
    bg_image_path: str,
    out_mp4_path: str,
    duration_sec: float,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
) -> str:
    """Convert a still background image into a full-timeline Ken Burns MP4."""
    dur = max(1.0, float(duration_sec or 5.0))
    if (
        os.path.isfile(out_mp4_path)
        and os.path.getmtime(out_mp4_path) >= os.path.getmtime(bg_image_path)
        and _probe_video_duration(out_mp4_path) >= dur - 0.25
    ):
        return out_mp4_path

    os.makedirs(os.path.dirname(out_mp4_path), exist_ok=True)
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    total_frames = max(int(math.ceil(dur * fps)), fps)
    # Slow smooth Ken Burns zoom-in (1.0 -> 1.12) with subtle vertical drift
    scale_w = width * 2
    scale_h = height * 2
    vf = (
        f"scale={scale_w}:{scale_h}:force_original_aspect_ratio=increase,"
        f"crop={scale_w}:{scale_h},"
        f"zoompan=z='1+0.12*on/{max(1, total_frames - 1)}':"
        f"x='iw/2-(iw/zoom/2)':"
        f"y='ih/2-(ih/zoom/2)-12*on/{max(1, total_frames - 1)}':"
        f"d={total_frames}:s={width}x{height}:fps={fps},"
        f"format=yuv420p"
    )
    tmp_path = f"{out_mp4_path}.tmp.mp4"
    cmd = [
        ffmpeg, "-y", "-loop", "1", "-i", bg_image_path,
        "-vf", vf,
        "-t", f"{dur:.3f}",
        "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        tmp_path,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=240)
    os.replace(tmp_path, out_mp4_path)
    return out_mp4_path


def build_plan(
    *,
    slug: str,
    script_text: str,
    meta: Dict[str, Any],
    audio_timing: Dict[str, Any],
    caption_style: Optional[Dict[str, Any]],
    audio_asset: str,
    width: int,
    height: int,
    scene_count: Optional[int] = None,
    background_source: Optional[str] = None,
    bg_image_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Build and return a complete EditPlan dict. Caller persists it."""
    duration = float(audio_timing.get("duration_sec") or 0.0)
    if duration <= 0:
        raise ValueError("Voiceover duration is zero; upload a valid vo.* file first.")

    fmt = str(meta.get("format") or "reel")
    theme = str(meta.get("template_id") or "paper-3d-motion")
    aspect = "16:9" if fmt == "long" else "9:16"
    style_pack = STICKMAN_STYLE_BY_THEME.get(theme, "parchment_ink")
    captions = build_captions(script_text, audio_timing, rtl=True)
    if not captions:
        raise ValueError("Could not derive captions from script.txt; provide narration text.")

    sections = build_scene_sections(duration, captions, scene_count=scene_count)
    if not sections:
        raise ValueError("Could not derive scene sections from the voiceover timing.")

    brolls: List[Dict[str, Any]] = []
    sfx: List[Dict[str, Any]] = [{"asset": "whoosh-in", "atSec": 0.05, "volume": 0.4}]

    bg_src = str(background_source or meta.get("background_source") or "default").strip().lower()
    use_flow_bg = bg_src == "flow" and bool(bg_image_path and os.path.isfile(bg_image_path))
    if use_flow_bg:
        bg_mp4_path = os.path.join(stickman_bridge.VIEDIT_PROJECTS_DIR, slug, "work", "brolls", "reel_bg.mp4")
        build_ken_burns_bg_clip(bg_image_path, bg_mp4_path, duration, width=width, height=height, fps=30)
        brolls.append({
            "asset": "brolls/reel_bg.mp4",
            "startSec": 0,
            "endSec": round(duration, 2),
            "mode": "fullscreen",
            "opacity": 1,
        })

    for index, section in enumerate(sections):
        start = float(section["startSec"])
        end = float(section["endSec"])
        scene_dur = max(1.2, end - start)
        section_text = str(section.get("text") or "")
        if index == len(sections) - 1 and CTA_RE.search(section_text):
            template_key = "CELEBRATION_VICTORY"
        else:
            template_key = match_stickman_template(section_text, index, aspect)
        scene_id = f"auto_scene_{index + 1:02d}"
        result = stickman_bridge.render_stickman_studio_scene(
            slug,
            scene_id,
            template_key,
            scene_dur,
            style_pack=style_pack,
            width=width,
            height=height,
            fps=30,
            transparent=use_flow_bg,
            params={"title": str(section.get("text") or "")[:160]},
        )
        asset = str(result.get("asset") or "").replace("work/", "", 1)
        if not asset:
            raise ValueError(f"Stickman scene render did not return an asset for {scene_id}")
        brolls.append({
            "asset": asset,
            "startSec": round(start, 2),
            "endSec": round(end, 2),
            "mode": "overlay" if use_flow_bg else "fullscreen",
            "opacity": 1,
        })
        if start > 0.1:
            sfx.append({"asset": "paper-turn", "atSec": round(start, 2), "volume": 0.42})

    is_paper = theme != "flow-cinematic"
    caption_style_final = dict(DEFAULT_CAPTION_STYLE if is_paper else {
        **DEFAULT_CAPTION_STYLE,
        "font": "cairo",
        "textColor": "#FFFFFF",
        "highlightColor": "#F59E0B",
        "strokeColor": "rgba(0, 0, 0, 0.85)",
        "strokeWidth": 2,
    })
    if isinstance(caption_style, dict) and caption_style:
        caption_style_final.update(caption_style)

    plan: Dict[str, Any] = {
        "aspectPreset": aspect,
        "width": width,
        "height": height,
        "fps": 30,
        "backgroundColor": "#EADBC0" if is_paper else "#0D0C0A",
        "colorPreset": "clean",
        "cameraMotion": "none",
        "videoEffect": "none",
        "normalizeAudio": False,
        "cuts": [],
        "audioTrack": {
            "asset": audio_asset,
            "startSec": 0,
            "volume": 1,
            "duckDuringSpeech": False,
        },
        "captionStyle": caption_style_final,
        "captions": captions,
        "sfx": sfx,
        "visualEffects": {
            "vignette": {"enabled": True, "strength": 0.12 if is_paper else 0.2},
            "filmGrain": {"enabled": True, "amount": 0.04 if is_paper else 0.06},
        },
        "motionOverlays": [
            {
                "template": "grid-bg",
                "startSec": 0,
                "endSec": round(duration, 2),
                "layer": "background",
                "placement": "fullscreen",
                "theme": "editorial" if is_paper else "dark",
                "transparent": False,
                "rtl": True,
                "title": "",
            }
        ] if (is_paper and not use_flow_bg) else [],
        "brolls": brolls,
        "hyperframes": [],
        "snippets": [],
    }
    return {
        "plan": plan,
        "summary": {
            "duration_sec": round(duration, 2),
            "scene_count": len(sections),
            "background_source": "flow" if use_flow_bg else "default",
            "caption_count": len(captions),
            "style_pack": style_pack,
            "templates": [b.get("asset") for b in brolls],
        },
    }
