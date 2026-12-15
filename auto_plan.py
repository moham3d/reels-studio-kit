"""Deterministic edit-plan builder for the simple script/VO/thumbnail pipeline.

The goal is to remove the need for an agent to hand-author edit_plan.json:
given a script, a voiceover, and the reel's style presets, build a complete
plan with full-timeline vertical procedural scenes + synced captions.

Visuals come from existing background plates (Flow-generated images/videos) and
local EffectCraft overlays. No procedural scenes are generated: without a plate
the scaffold fails loudly and asks for an agent-authored plan.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple

import overlay_renderer
import plate_prompt
import snippet_catalog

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

VIEDIT_PROJECTS_DIR = os.path.abspath(
    os.environ.get("VIEDIT_PROJECTS_DIR")
    or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "viedit_projects")
)

STRICT_POP_FONTS = ("lalezar",)

DEFAULT_CAPTION_STYLE = {
    "font": "lalezar",
    "preset": "word-pill",
    "animation": "pop",
    "position": "bottom",
    "fontSize": 52,
    "textColor": "#FFFFFF",
    "highlightColor": "#FACC15",
    "strokeColor": "rgba(0, 0, 0, 0.85)",
    "strokeWidth": 1,
    "backgroundColor": "rgba(10, 12, 18, 0.78)",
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


MAX_STILL_DURATION_SEC = 5.0
TARGET_SCENE_DURATION_SEC = 4.5


def _default_scene_count(duration: float) -> int:
    if duration <= 9.0:
        return 2
    count = int(math.ceil(duration / TARGET_SCENE_DURATION_SEC))
    return max(2, min(20, count))


def _split_long_section(
    start: float,
    end: float,
    captions: List[Dict[str, Any]],
    max_sec: float = MAX_STILL_DURATION_SEC,
) -> List[Tuple[float, float, str]]:
    """Split any section longer than ``max_sec`` into <= max_sec shots."""
    dur = end - start
    if dur <= max_sec:
        texts = [
            c["text"] for c in captions
            if float(c["endSec"]) > start and float(c["startSec"]) < end
        ]
        return [(round(start, 2), round(end, 2), " ".join(texts).strip())]

    parts = max(2, int(math.ceil(dur / TARGET_SCENE_DURATION_SEC)))
    boundaries = [start]
    for i in range(1, parts):
        target = start + dur * i / parts
        best = target
        best_delta = dur / parts * 0.35
        for cap in captions:
            for key in ("startSec", "endSec"):
                candidate = float(cap.get(key) or 0.0)
                if start + 0.8 <= candidate <= end - 0.8:
                    delta = abs(candidate - target)
                    if delta < best_delta:
                        best = candidate
                        best_delta = delta
        if best > boundaries[-1] + 0.5 and end - best >= 0.5:
            boundaries.append(best)
        else:
            boundaries.append(target)
    boundaries.append(end)

    out: List[Tuple[float, float, str]] = []
    for i in range(len(boundaries) - 1):
        s_t = round(boundaries[i], 2)
        e_t = round(boundaries[i + 1], 2)
        if e_t <= s_t + 0.2:
            continue
        texts = [
            c["text"] for c in captions
            if float(c["endSec"]) > s_t and float(c["startSec"]) < e_t
        ]
        out.append((s_t, e_t, " ".join(texts).strip()))
    return out


def build_scene_sections(
    duration: float,
    captions: List[Dict[str, Any]],
    *,
    scene_count: Optional[int] = None,
) -> List[Dict[str, Any]]:
    count = int(scene_count or _default_scene_count(duration))
    count = max(1, min(24, count))
    if duration <= 0:
        return []
    if count == 1 and duration <= MAX_STILL_DURATION_SEC:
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
        for s_t, e_t, seg_text in _split_long_section(start, end, captions):
            sections.append({
                "startSec": s_t,
                "endSec": e_t,
                "text": seg_text,
            })
    return sections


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


_TEMPLATE_RULES: List[Tuple[str, re.Pattern[str]]] = [
    ("lens", re.compile(
        r"microscop|lens|magnif|cell|plankton|specimen|organis|shell|fossil|"
        r"مجهر|عدسة|كائنات|خلية|أصداف|أحافير|فحص|تفاصيل",
        re.IGNORECASE,
    )),
    ("water", re.compile(
        r"ocean|sea|water|liquid|marine|wave|current|submerged|underwater|tethys|"
        r"بحر|محيط|ماء|مياه|بحرية|تيارات|سائل|أمواج|تيثيس|غمر",
        re.IGNORECASE,
    )),
    ("strata", re.compile(
        r"strata|layer|chalk|limestone|sediment|rock|erosion|wind|sand|carv|deposit|mushroom|"
        r"طبقات|طباشير|صخور|رواسب|تترسب|تراكم|نحت|رياح|رمال|مشروم|تكوينات",
        re.IGNORECASE,
    )),
    ("map", re.compile(
        r"egypt|desert|oasis|farafra|map|region|coast|area|place|location|reserve|"
        r"مصر|صحراء|واحة|الفرافرة|خريطة|منطقة|مكان|محمية|أرض|قاع|شمال|غرب",
        re.IGNORECASE,
    )),
    ("timeline", re.compile(
        r"million|year|century|era|period|cretaceous|ancient|ago|history|\b(?:19|20)\d{2}\b|"
        r"مليون|سنة|سنين|عام|عصر|تاريخ|قرن|قديم|طباشيري|متأخر|٢٠٠٢",
        re.IGNORECASE,
    )),
    ("radar", re.compile(
        r"radar|sonar|signal|detect|scan|pulse|seismic|quake|frequency|satellite|"
        r"رادار|سونار|إشارة|كشف|مسح|نبض|زلزال|تردد|قمر صناعي",
        re.IGNORECASE,
    )),
    ("lightning", re.compile(
        r"lightning|thunder|electric|volt|energy|bolt|shock|power|surge|spark|"
        r"برق|رعد|كهرباء|طاقة|صاعقة|شرارة|انفجار",
        re.IGNORECASE,
    )),
    ("rain", re.compile(
        r"rain|storm|downpour|monsoon|drizzle|flood|"
        r"مطر|أمطار|عاصفة|فيضان|سيول",
        re.IGNORECASE,
    )),
    ("snow", re.compile(
        r"snow|blizzard|ice|frost|ash|volcan|winter|freeze|"
        r"ثلج|ثلوج|جليد|رماد|بركان|شتاء|تجمد",
        re.IGNORECASE,
    )),
    ("sparks", re.compile(
        r"fire|flame|ember|burn|lava|magma|torch|heat|inferno|"
        r"نار|لهب|جمر|حريق|حمم|بركان|شعلة|حرارة",
        re.IGNORECASE,
    )),
    ("blueprint", re.compile(
        r"blueprint|architect|engineer|structure|design|plan|diagram|temple|pyramid|chamber|"
        r"مخطط|هندسة|بناء|تصميم|هيكل|معبد|هرم|غرفة|معماري",
        re.IGNORECASE,
    )),
    ("gauge", re.compile(
        r"percent|%|ratio|rate|probability|chance|temperature|pressure|degree|"
        r"نسبة|معدل|احتمال|درجة|ضغط|بالمئة",
        re.IGNORECASE,
    )),
    ("progress", re.compile(
        r"progress|stage|step|level|growth|increase|capacity|limit|"
        r"تقدم|مرحلة|خطوة|مستوى|نمو|زيادة|قدرة",
        re.IGNORECASE,
    )),
    ("spotlight", re.compile(
        r"discover|reveal|secret|hidden|mystery|clue|focus|highlight|artifact|"
        r"اكتشاف|سر|مخفي|غموض|لغز|دليل|أثر|كنز",
        re.IGNORECASE,
    )),
    ("quote", re.compile(
        r"said|quote|wrote|inscription|text|book|manuscript|papyrus|legend|"
        r"قال|مقولة|كتب|نقش|بردية|مخطوطة|أسطورة|كتاب",
        re.IGNORECASE,
    )),
    ("number", re.compile(
        r"\d+|[٠-٩]+|stat|count|figure|عدد|كم|متر|مليار|ألف",
        re.IGNORECASE,
    )),
]

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def select_overlay_template(text: str) -> Tuple[str, Dict[str, Any]]:
    """Choose an EffectCraft overlay template and values for a scene line.

    Fails loudly with ValueError if no template fits; never falls back to a text card.
    """
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        raise ValueError("Cannot select overlay template for empty scene text.")

    matched_tpl: Optional[str] = None
    for tpl, pattern in _TEMPLATE_RULES:
        if pattern.search(clean):
            matched_tpl = tpl
            break

    if not matched_tpl:
        raise ValueError(
            f"No overlay template fits scene text: {clean!r}. "
            "Cannot fall back to a text card."
        )

    short_label = clean[:48].rstrip("،,.!?؛;:")
    norm_digits = clean.translate(_ARABIC_DIGITS)
    num_match = re.search(r"(\d+(?:\.\d+)?)", norm_digits)

    if matched_tpl == "lens":
        return "lens", {"label": short_label, "scale_text": "×400", "accent": "#F2C759"}
    if matched_tpl == "water":
        return "water", {"label": short_label, "depth_text": "Tethys Sea", "accent": "#5AC8FA"}
    if matched_tpl == "strata":
        return "strata", {"label": short_label, "layers": 4, "accent": "#E6C79C"}
    if matched_tpl == "map":
        return "map", {"label": short_label, "region": short_label, "accent": "#F2C759"}
    if matched_tpl == "timeline":
        date_str = num_match.group(1) if num_match else "80M"
        if "million" in clean.lower() or "مليون" in clean:
            date_str = f"{date_str}M"
        return "timeline", {"date": date_str, "label": short_label, "accent": "#F2C759"}
    if matched_tpl == "radar":
        return "radar", {"label": short_label, "accent": "#38BDF8"}
    if matched_tpl == "lightning":
        return "lightning", {"accent": "#60A5FA"}
    if matched_tpl == "rain":
        return "rain", {"accent": "#CBD5E1"}
    if matched_tpl == "snow":
        return "snow", {"accent": "#F8FAFC"}
    if matched_tpl == "sparks":
        return "sparks", {"style": "fire", "accent": "#FBBF24", "accent2": "#EA580C"}
    if matched_tpl == "blueprint":
        return "blueprint", {"label": short_label, "accent": "#38BDF8"}
    if matched_tpl == "gauge":
        val = float(num_match.group(1)) if num_match else 78.0
        return "gauge", {"value": min(100.0, val), "label": short_label, "accent": "#F2C759"}
    if matched_tpl == "progress":
        val = float(num_match.group(1)) if num_match else 75.0
        return "progress", {"value": min(100.0, val), "label": short_label, "accent": "#F2C759"}
    if matched_tpl == "spotlight":
        return "spotlight", {"label": short_label, "accent": "#F2C759"}
    if matched_tpl == "quote":
        return "quote", {"label": short_label, "accent": "#F2C759"}
    # number
    val = float(num_match.group(1)) if num_match else 100.0
    return "number", {"value": val, "label": short_label, "accent": "#F2C759"}


def _as_plate_prompt(value: Any, fallback_subject: str = "") -> Any:
    """Normalize any stored prompt into a compliant JSON plate prompt.

    A dict *or* a JSON string is kept as-is when it validates; an incomplete or
    prose prompt is rebuilt from its own subject (never wrapped as literal JSON
    text, which would send the raw braces to Flow as the drawing subject).
    """
    obj = plate_prompt.parse_plate_prompt(value)
    if obj is not None and plate_prompt.validate_plate_prompt(obj)["valid"]:
        return obj
    subject = ""
    if isinstance(obj, dict):
        subject = str(obj.get("subject") or "").strip()
        objs = obj.get("objects")
        if not subject and isinstance(objs, list) and objs and isinstance(objs[0], dict):
            subject = str(objs[0].get("name") or "").strip()
    if not subject:
        text = str(value or "").strip()
        subject = "" if text.startswith("{") else text
    return plate_prompt.build_plate_prompt(subject or fallback_subject)


def _discover_background_plates(slug: str, meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return existing background plates (Flow images) for reuse across shots."""
    plates: List[Dict[str, Any]] = []
    seen_assets: set[str] = set()
    for sc in meta.get("scenes") or []:
        if not isinstance(sc, dict):
            continue
        asset = str(sc.get("broll_asset") or sc.get("asset") or "").strip()
        if not asset:
            continue
        if not asset.startswith("brolls/"):
            asset = f"brolls/{os.path.basename(asset)}"
        if asset in seen_assets:
            continue
        seen_assets.add(asset)
        plates.append({
            "asset": asset,
            "prompt": sc.get("prompt") if isinstance(sc.get("prompt"), dict) else str(sc.get("prompt") or ""),
            "media_type": "image",
            "job_id": str(sc.get("job_id") or ""),
        })
    if plates:
        return plates

    scenes_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work", "brolls")
    if os.path.isdir(scenes_dir):
        for fname in sorted(os.listdir(scenes_dir)):
            if os.path.splitext(fname)[1].lower() in (".jpg", ".jpeg", ".png", ".webp"):
                plates.append({
                    "asset": f"brolls/{fname}",
                    "prompt": "",
                    "media_type": "image",
                    "job_id": "",
                })
    return plates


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
    theme = str(meta.get("template_id") or "flow-images")
    if theme not in ("flow-images", "flow-videos"):
        theme = "flow-images"
    aspect = "16:9" if fmt == "long" else "9:16"
    captions = build_captions(script_text, audio_timing, rtl=True)
    if not captions:
        raise ValueError("Could not derive captions from script.txt; provide narration text.")

    sections = build_scene_sections(duration, captions, scene_count=scene_count)
    if not sections:
        raise ValueError("Could not derive scene sections from the voiceover timing.")

    brolls: List[Dict[str, Any]] = []
    scenes_out: List[Dict[str, Any]] = []
    sfx: List[Dict[str, Any]] = [{"asset": "whoosh-in", "atSec": 0.05, "volume": 0.4}]

    bg_src = str(background_source or meta.get("background_source") or "default").strip().lower()
    use_flow_bg = bg_src == "flow" and bool(bg_image_path and os.path.isfile(bg_image_path))
    if use_flow_bg:
        bg_mp4_path = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work", "brolls", "reel_bg.mp4")
        build_ken_burns_bg_clip(bg_image_path, bg_mp4_path, duration, width=width, height=height, fps=30)

    plates = _discover_background_plates(slug, meta)
    overlays_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug, "work", "overlays")
    os.makedirs(overlays_dir, exist_ok=True)

    for index, section in enumerate(sections):
        start = float(section["startSec"])
        end = float(section["endSec"])
        scene_dur = max(0.5, round(end - start, 2))
        section_text = str(section.get("text") or "")
        scene_id = f"auto_scene_{index + 1:02d}"

        # 1) Select overlay template & values (fails loudly if no template fits; never falls back to a card)
        tpl, tpl_values = select_overlay_template(section_text)

        # 2) Render transparent local EffectCraft overlay (CPU only, never calls Flow)
        overlay_rel = f"overlays/{scene_id}.mov"
        overlay_abs = os.path.join(overlays_dir, f"{scene_id}.mov")
        ov_res = overlay_renderer.render_overlay(
            tpl,
            tpl_values,
            overlay_abs,
            duration_sec=scene_dur,
            width=width,
            height=height,
            fps=30,
        )

        # 3) Reuse existing background plate across shots (zero extra Flow calls)
        if plates:
            plate = plates[min(len(plates) - 1, int(index * len(plates) / max(1, len(sections))))]
            plate_asset = plate["asset"]
            plate_prompt_val = plate["prompt"]
            plate_job_id = plate["job_id"]
        elif use_flow_bg:
            plate_asset = "brolls/reel_bg.mp4"
            raw_bg_p = meta.get("bg_prompt")
            plate_prompt_val = _as_plate_prompt(raw_bg_p, section_text[:120])
            plate_job_id = ""
        else:
            # No plate means nothing legitimate to put on screen: fail loudly
            # instead of inventing a procedural scene.
            raise ValueError(
                "No background plate for this shot. Procedural scenes are not generated: "
                "generate Flow plates (POST /reels/api/{reel_id}/generate-scenes) and keep scenes[] with a "
                "background asset, or set background_source='flow' with a reel_bg image, or author brolls[] "
                "in edit_plan.json yourself."
            )

        # Composition order: plate (alternating Ken Burns) -> overlay with alpha -> captions on top
        _kb_cycle = ("zoom-in", "pan-right", "zoom-out", "pan-left", "zoom-pan-diag")
        brolls.append({
            "asset": plate_asset,
            "startSec": round(start, 2),
            "endSec": round(end, 2),
            "mode": "fullscreen",
            "opacity": 1,
            "kenBurns": _kb_cycle[index % len(_kb_cycle)],
        })
        brolls.append({
            "asset": overlay_rel,
            "startSec": round(start, 2),
            "endSec": round(end, 2),
            "mode": "overlay",
            "opacity": 1,
        })
        scenes_out.append({
            "id": scene_id,
            "start_sec": round(start, 2),
            "end_sec": round(end, 2),
            "background": {
                "asset": plate_asset,
                "prompt": plate_prompt_val,
                "media_type": "image",
                "job_id": plate_job_id,
            },
            "overlay": {
                "template": tpl,
                "values": tpl_values,
                "renderer": "effectcraft",
                "asset": overlay_rel,
                "duration_sec": ov_res["duration_sec"],
            },
        })
        if start > 0.1:
            sfx.append({"asset": "paper-turn", "atSec": round(start, 2), "volume": 0.42})

    caption_style_final = dict(DEFAULT_CAPTION_STYLE)
    if isinstance(caption_style, dict) and caption_style:
        caption_style_final.update(caption_style)
    if str(caption_style_final.get("font") or "") not in STRICT_POP_FONTS:
        caption_style_final["font"] = "lalezar"
    caption_style_final["preset"] = "word-pill"
    caption_style_final["animation"] = "pop"

    plan: Dict[str, Any] = {
        "aspectPreset": aspect,
        "width": width,
        "height": height,
        "fps": 30,
        "backgroundColor": "#EADBC0",
        "colorPreset": "parchment-warm",
        "brollTransition": {"type": "ink-wash", "durationSec": 0.45},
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
            "vignette": {"enabled": True, "amount": 0.22, "color": "#2A1A0E"},
            "filmGrain": {"enabled": True, "amount": 0.05},
        },
        "motionOverlays": [],
        "brolls": brolls,
        "scenes": scenes_out,
        "snippets": [],
    }
    # Burn the reel's own title into the reserved title band (Arabic title from metadata).
    plan_title = re.sub(r"\s+", " ", str(meta.get("title") or "")).strip()
    if plan_title:
        plan["title"] = plan_title
        plan["titleStyle"] = {"fontSize": 56}
    return {
        "plan": plan,
        "summary": {
            "duration_sec": round(duration, 2),
            "scene_count": len(sections),
            "background_source": "flow" if use_flow_bg else "default",
            "caption_count": len(captions),
            "generator": "heuristic_scaffold",
            "creative": False,
            "templates": [b.get("asset") for b in brolls],
        },
    }
