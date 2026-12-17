"""Full-reel deterministic HTML/CSS/SVG Playwright renderer for Reels Studio motion_lane.

Supports 4 built-in motion-graphic style modes:
  - evidence-board   : Dark cork 3D tilted camera fly-over (move->dwell, RTL clip-wipe)
  - glass-ui         : Pale-blue grid, glossy spheres, white glass app cards, cursor clicks
  - neon-glow        : Pure #000 void + feathered green/red radial glows, frosted mannequin
  - editorial-cutout : Pinterest-inspired dark/light polarity flips, dotted/square grid,
                       taped/halftone cutouts, diagonal hairlines, crimson accent word
"""

from __future__ import annotations

import functools
import http.server
import json
import os
import re
import shutil
import subprocess
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from playwright.sync_api import sync_playwright

import bgm_catalog
import chrome_overlay_renderer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MOTION_LANE_DIR = os.path.join(BASE_DIR, "motion_lane")
VIEDIT_FONTS_DIR = os.path.join(BASE_DIR, "viedit", "assets", "fonts")
VECTORS_DIR = os.path.join(BASE_DIR, "libraries", "vectors")
CUSTOM_TEMPLATES_PATH = os.path.join(BASE_DIR, "data", "custom_motion_templates.json")
TEMPLATE_PREVIEWS_DIR = os.path.join(BASE_DIR, "static", "templates")
_CUSTOM_TPL_LOCK = threading.Lock()
_CUSTOM_TPL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,60}$")
AUTO_SFX_DEFAULT = False

MOTION_STYLES: Dict[str, Dict[str, Any]] = {
    "evidence-board": {
        "id": "evidence-board",
        "name": "Evidence Board Fly-Over",
        "description": "Continuous 3D tilted virtual camera over a spot-lit dark cork board of pinned polaroids, reports, sticky notes, maps, red-pen circle, and 3-card suspect lineup.",
        "templates": ["polaroid", "report", "sticky", "map", "lineup", "wide"],
        "default_template": "polaroid",
        "lead_sec": 0.15,
        "dither": False,
        "default_sfx": {"enter": "paper-turn", "accent": "paper-rustle"},
    },
    "glass-ui": {
        "id": "glass-ui",
        "name": "Glass UI Explainer",
        "description": "Pale-blue grid canvas with floating glossy 3D spheres, top pill badge, blur-in/out white glass app windows, animated cursor click rings, progress meters, and 1 gradient hero word per beat.",
        "templates": ["hero", "app-card", "step-card", "compare", "cta"],
        "default_template": "app-card",
        "lead_sec": 0.08,
        "dither": False,
        "default_sfx": {"enter": "swoosh-soft", "click": "pop", "step": "tick"},
    },
    "neon-glow": {
        "id": "neon-glow",
        "name": "Neon Glow Explainer",
        "description": "Pure #000 void lit by feathered neon-green (good/growth) or red (bad/loss) corner glows with dip-through-black flips, two-layer text halos, frosted-glass mannequins, counters, and S-curve graphs.",
        "templates": ["statement", "mannequin", "counter", "graph", "crowd", "break-card"],
        "default_template": "statement",
        "lead_sec": 0.08,
        "dither": True,
        "default_sfx": {"enter": "whoosh-in", "impact": "thump"},
    },
    "editorial-cutout": {
        "id": "editorial-cutout",
        "name": "Editorial Cutout & Grid",
        "description": "Pinterest-inspired dark/light polarity flips combining halftone cutouts, masking-taped photo cards, sweeping curve bands, quiet-luxury square grid with diagonal hairlines, and one crimson keyword.",
        "templates": ["halftone-hook", "curve-band", "taped-cutout", "diagonal-frame", "pushpin-card"],
        "default_template": "taped-cutout",
        "lead_sec": 0.08,
        "dither": False,
        "default_sfx": {"enter": "paper-turn", "flip": "thump", "sweep": "whoosh-in"},
    },
}


class MotionLaneError(RuntimeError):
    """Raised when motion_lane validation or rendering fails."""


def _load_custom_motion_templates() -> Dict[str, Dict[str, Any]]:
    if not os.path.isfile(CUSTOM_TEMPLATES_PATH):
        return {}
    try:
        with open(CUSTOM_TEMPLATES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            out: Dict[str, Dict[str, Any]] = {}
            for k, v in data.items():
                if isinstance(v, dict):
                    item = dict(v)
                    purl = str(item.get("preview_url") or "")
                    if purl.startswith("/static/templates/"):
                        item["preview_url"] = "/reels/templates-assets/" + purl[len("/static/templates/"):]
                    out[k] = item
            return out
    except Exception:
        pass
    return {}


def _save_custom_motion_templates(data: Dict[str, Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(CUSTOM_TEMPLATES_PATH), exist_ok=True)
    tmp = f"{CUSTOM_TEMPLATES_PATH}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CUSTOM_TEMPLATES_PATH)


def list_custom_motion_templates() -> Dict[str, Any]:
    """List all agent-submitted custom motion_lane HTML/CSS/JS templates with preview URLs."""
    with _CUSTOM_TPL_LOCK:
        items = list(_load_custom_motion_templates().values())
    return {
        "count": len(items),
        "templates": sorted(items, key=lambda x: str(x.get("id") or "")),
    }


def register_custom_motion_template(payload: Dict[str, Any], render_preview: bool = True) -> Dict[str, Any]:
    """Register or update a custom motion_lane HTML/CSS/JS template and auto-render its PNG preview."""
    if not isinstance(payload, dict):
        raise ValueError("Template payload must be a JSON object.")
    raw_id = str(payload.get("id") or "").strip().lower()
    if not _CUSTOM_TPL_ID_RE.match(raw_id):
        raise ValueError("Template id must match ^[a-z0-9][a-z0-9_-]{1,60}$ (e.g. 'pastel-diorama').")
    render_js = str(payload.get("render_js") or "").strip()
    if not render_js:
        raise ValueError("render_js is required (JS body receiving: stage, beat, localT, bDur, ctx, ML).")
    if len(render_js) > 40000:
        raise ValueError("render_js exceeds 40 KB limit.")
    css = str(payload.get("css") or "")
    if len(css) > 20000:
        raise ValueError("css exceeds 20 KB limit.")

    name = str(payload.get("name") or raw_id.replace("-", " ").title()).strip()
    description = str(payload.get("description") or "").strip()
    tags = [str(t).strip() for t in (payload.get("tags") or []) if str(t).strip()]
    lang = str(payload.get("lang") or "ar").strip().lower()
    sample_beat = dict(payload.get("sample_beat") or {})
    sample_beat.setdefault("text", "معاينة القالب" if lang.startswith("ar") else "Template Preview")
    sample_beat.setdefault("accent_word", "القالب" if lang.startswith("ar") else "Preview")
    sample_beat["template"] = raw_id
    sample_beat["start_sec"] = 0.0
    sample_beat["end_sec"] = max(1.5, float(sample_beat.get("end_sec") or 3.0))

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    preview_fname = f"motion_{raw_id}.png"
    preview_url = f"/reels/templates-assets/{preview_fname}"

    record: Dict[str, Any] = {
        "id": raw_id,
        "name": name,
        "style": "custom",
        "description": description,
        "tags": tags,
        "lang": lang,
        "css": css,
        "render_js": render_js,
        "sample_beat": sample_beat,
        "preview_url": preview_url,
        "updated_at": now,
    }

    if render_preview:
        os.makedirs(TEMPLATE_PREVIEWS_DIR, exist_ok=True)
        preview_plan = {
            "style": "custom",
            "lang": lang,
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "beats": [sample_beat],
            "_custom_templates": {raw_id: {"css": css, "render_js": render_js}},
        }
        tmp_dir = os.path.join(TEMPLATE_PREVIEWS_DIR, f"_tmp_{raw_id}")
        try:
            stills_res = render_motion_stills(
                preview_plan,
                tmp_dir,
                times=[min(1.2, sample_beat["end_sec"] * 0.5)],
                contact_sheet=False,
                scale=0.45,
            )
            if not stills_res["stills"] or not os.path.isfile(stills_res["stills"][0]["path"]):
                raise MotionLaneError("Preview still render produced no PNG.")
            os.replace(stills_res["stills"][0]["path"], os.path.join(TEMPLATE_PREVIEWS_DIR, preview_fname))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    with _CUSTOM_TPL_LOCK:
        all_tpls = _load_custom_motion_templates()
        if raw_id in all_tpls and all_tpls[raw_id].get("created_at"):
            record["created_at"] = all_tpls[raw_id]["created_at"]
        else:
            record["created_at"] = now
        all_tpls[raw_id] = record
        _save_custom_motion_templates(all_tpls)

    return {"status": "ok", "template": record, "preview_url": preview_url}


def delete_custom_motion_template(template_id: str) -> bool:
    raw_id = str(template_id or "").strip().lower()
    if not raw_id:
        return False
    with _CUSTOM_TPL_LOCK:
        all_tpls = _load_custom_motion_templates()
        if raw_id not in all_tpls:
            return False
        del all_tpls[raw_id]
        _save_custom_motion_templates(all_tpls)
    prev_path = os.path.join(TEMPLATE_PREVIEWS_DIR, f"motion_{raw_id}.png")
    if os.path.isfile(prev_path):
        try:
            os.remove(prev_path)
        except Exception:
            pass
    return True


def list_motion_styles() -> Dict[str, Any]:
    custom = list_custom_motion_templates()
    return {
        "version": 1,
        "styles": list(MOTION_STYLES.values()),
        "custom_templates": custom["templates"],
        "custom_templates_count": custom["count"],
        "schema": {
            "style": "One of: " + ", ".join(list(MOTION_STYLES.keys()) + ["custom"]),
            "lang": "'ar' (RTL) or 'en' (LTR)",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "auto_sfx": AUTO_SFX_DEFAULT,
            "auto_sfx_note": (
                "Default false (silent cuts). Set auto_sfx: true to auto-map bundled SFX per beat "
                "(whoosh-in/pop/paper-turn/shimmer by style, aligned via measured t_hit); "
                "explicit sfx[] events always play regardless."
            ),
            "beats": [
                {
                    "id": "b1",
                    "start_sec": 0.0,
                    "end_sec": 3.0,
                    "anchor": "optional word/phrase in VO for Whisper auto-alignment",
                    "template": "style-specific template name (or custom template id when style='custom')",
                    "text": "Short headline (1-6 words)",
                    "accent_word": "Single highlighted keyword",
                    "subtitle": "Optional secondary line",
                    "tone": "green|red|dark|light|blue|warning|success",
                    "props": {"kind": "portrait|map|keyboard|bills|lantern|document", "image_url": "/reel-assets/... or /vectors/..."},
                }
            ],
        },
    }


def _normalize_word(w: str) -> str:
    w = re.sub(r"[\u064B-\u065F\u0670]", "", str(w or ""))
    w = re.sub(r"[^\w\u0600-\u06FF]+", "", w).lower().strip()
    return w


def load_asr_words(reel_dir: str, viedit_proj_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """Load Whisper word-level timestamps from a reel or viedit project directory."""
    candidates = []
    if viedit_proj_dir:
        candidates.append(os.path.join(viedit_proj_dir, "work", "asr.json"))
        candidates.append(os.path.join(viedit_proj_dir, "work", "words.json"))
    candidates.extend([
        os.path.join(reel_dir, "asr.json"),
        os.path.join(reel_dir, "words.json"),
    ])
    raw = None
    for path in candidates:
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                break
            except Exception:
                continue
    if not raw:
        return []

    words: List[Dict[str, Any]] = []

    def _push(text: str, start: Any, end: Any) -> None:
        t = str(text or "").strip()
        if not t:
            return
        try:
            s = float(start)
            e = float(end) if end is not None else s + 0.25
        except (TypeError, ValueError):
            return
        words.append({"word": t, "norm": _normalize_word(t), "start": s, "end": max(s, e)})

    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                _push(item.get("word") or item.get("text") or "", item.get("start"), item.get("end"))
    elif isinstance(raw, dict):
        if isinstance(raw.get("words"), list):
            for item in raw["words"]:
                if isinstance(item, dict):
                    _push(item.get("word") or item.get("text") or "", item.get("start"), item.get("end"))
        elif isinstance(raw.get("segments"), list):
            for seg in raw["segments"]:
                if isinstance(seg, dict) and isinstance(seg.get("words"), list):
                    for item in seg["words"]:
                        if isinstance(item, dict):
                            _push(item.get("word") or item.get("text") or "", item.get("start"), item.get("end"))
                elif isinstance(seg, dict):
                    _push(seg.get("text") or "", seg.get("start"), seg.get("end"))
        elif isinstance(raw.get("transcription"), list):
            for seg in raw["transcription"]:
                if isinstance(seg, dict):
                    offs = seg.get("offsets") or {}
                    s = offs.get("from", 0) / 1000.0 if "from" in offs else seg.get("start", 0)
                    e = offs.get("to", 0) / 1000.0 if "to" in offs else seg.get("end", s)
                    _push(seg.get("text") or "", s, e)
    return words


def validate_and_normalize_plan(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize a motion_plan.json dictionary."""
    if not isinstance(plan, dict):
        raise ValueError("motion_plan must be a JSON object.")
    style = str(plan.get("style") or "").strip().lower()
    custom_all = _load_custom_motion_templates()
    inline_custom = plan.get("_custom_templates") if isinstance(plan.get("_custom_templates"), dict) else {}
    merged_custom = {**{k: {"css": v.get("css", ""), "render_js": v.get("render_js", "")} for k, v in custom_all.items()}, **inline_custom}

    if style == "custom":
        spec = {
            "templates": list(merged_custom.keys()),
            "default_template": next(iter(merged_custom.keys()), ""),
            "lead_sec": 0.08,
            "dither": False,
        }
    elif style in MOTION_STYLES:
        spec = MOTION_STYLES[style]
    else:
        raise ValueError(f"Unknown motion style {style!r}. Choose one of: {', '.join(list(MOTION_STYLES.keys()) + ['custom'])}")

    lang = str(plan.get("lang") or "ar").strip().lower()
    direction = str(plan.get("dir") or ("rtl" if lang.startswith("ar") else "ltr")).strip().lower()
    if direction not in ("rtl", "ltr"):
        direction = "rtl" if lang.startswith("ar") else "ltr"

    width = int(plan.get("width") or 1080)
    height = int(plan.get("height") or 1920)
    fps = max(15, min(60, int(plan.get("fps") or 30)))

    raw_beats = plan.get("beats")
    if not isinstance(raw_beats, list) or not raw_beats:
        raise ValueError("motion_plan.beats must be a non-empty list of beat objects.")

    wps = 2.3 if lang.startswith("ar") else 2.6
    cursor = 0.0
    norm_beats: List[Dict[str, Any]] = []
    for idx, b in enumerate(raw_beats):
        if not isinstance(b, dict):
            raise ValueError(f"beats[{idx}] must be an object.")
        text = str(b.get("text") or b.get("headline") or "").strip()
        if not text:
            raise ValueError(f"beats[{idx}].text is required.")
        tpl = str(b.get("template") or spec["default_template"]).strip().lower()
        if tpl not in spec["templates"]:
            raise ValueError(
                f"beats[{idx}].template {tpl!r} not valid for style '{style}'. "
                f"Allowed: {', '.join(spec['templates'])}"
            )
        has_start = b.get("start_sec") is not None
        has_end = b.get("end_sec") is not None
        if has_start:
            raw_start = float(b["start_sec"])
            if raw_start < 0:
                raise ValueError(f"beats[{idx}].start_sec must be >= 0 (got {raw_start}).")
            start_sec = raw_start
        else:
            start_sec = cursor
        if has_end:
            end_sec = float(b["end_sec"])
            if end_sec <= start_sec:
                raise ValueError(
                    f"beats[{idx}] must satisfy start_sec < end_sec (got {start_sec}..{end_sec})."
                )
        else:
            word_count = max(1, len((b.get("say") or text).split()))
            est = max(1.6, round(word_count / wps + 0.55, 2))
            end_sec = round(start_sec + est, 3)
        cursor = end_sec
        norm_beats.append({
            "id": str(b.get("id") or f"b{idx + 1}"),
            "start_sec": round(start_sec, 3),
            "end_sec": round(end_sec, 3),
            "anchor": str(b.get("anchor") or "").strip() or None,
            "say": str(b.get("say") or "").strip() or None,
            "template": tpl,
            "text": text,
            "accent_word": str(b.get("accent_word") or "").strip() or None,
            "subtitle": str(b.get("subtitle") or "").strip() or None,
            "tone": str(b.get("tone") or "").strip().lower() or None,
            "props": dict(b.get("props") or {}),
        })

    # Reject overlapping beats (F-03)
    ordered_beats = sorted(norm_beats, key=lambda x: (x["start_sec"], x["end_sec"]))
    for i in range(1, len(ordered_beats)):
        prev_b = ordered_beats[i - 1]
        cur_b = ordered_beats[i]
        if prev_b["end_sec"] > cur_b["start_sec"] + 1e-6:
            raise ValueError(
                f"Overlapping motion beats: '{prev_b['id']}' ({prev_b['start_sec']}..{prev_b['end_sec']}s) "
                f"overlaps '{cur_b['id']}' ({cur_b['start_sec']}..{cur_b['end_sec']}s)."
            )

    duration_sec = max(
        float(plan.get("duration_sec") or 0.0),
        max(b["end_sec"] for b in norm_beats),
    )
    if duration_sec > 92.0:
        raise ValueError(f"motion_plan duration {duration_sec:.1f}s exceeds 90s reel limit.")

    out_plan = {
        "version": 1,
        "style": style,
        "lang": lang,
        "dir": direction,
        "width": width,
        "height": height,
        "fps": fps,
        "duration_sec": round(duration_sec, 3),
        "title": str(plan.get("title") or "").strip() or None,
        "auto_sfx": bool(plan.get("auto_sfx", AUTO_SFX_DEFAULT)),
        "sfx": list(plan.get("sfx") or []),
        "meta": dict(plan.get("meta") or {}),
        "beats": norm_beats,
    }
    if style == "custom":
        used_ids = {b["template"] for b in norm_beats}
        out_plan["_custom_templates"] = {k: merged_custom[k] for k in used_ids if k in merged_custom}
    return out_plan


def align_plan_to_asr(plan: Dict[str, Any], asr_words: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Align beat start_sec to Whisper ASR words with visual-leads-voice anticipation."""
    norm = validate_and_normalize_plan(plan)
    if not asr_words:
        return norm
    lead = float((MOTION_STYLES.get(norm["style"]) or {}).get("lead_sec", 0.08))
    beats = [dict(b) for b in norm["beats"]]

    search_idx = 0
    matched_starts: List[Optional[float]] = []
    for b in beats:
        anchor_raw = b.get("anchor") or b.get("accent_word") or b.get("say") or b.get("text") or ""
        tokens = [_normalize_word(tok) for tok in str(anchor_raw).split() if _normalize_word(tok)]
        found_t: Optional[float] = None
        if tokens:
            target = tokens[0]
            for i in range(search_idx, len(asr_words)):
                w_norm = asr_words[i].get("norm") or _normalize_word(asr_words[i].get("word", ""))
                if w_norm and (w_norm == target or target in w_norm or w_norm in target):
                    found_t = max(0.0, float(asr_words[i]["start"]) - lead)
                    search_idx = i + 1
                    break
        matched_starts.append(found_t)

    # Apply matched starts monotonically
    if matched_starts and matched_starts[0] is not None:
        beats[0]["start_sec"] = round(min(beats[0]["start_sec"], matched_starts[0]), 3)
    for i in range(1, len(beats)):
        if matched_starts[i] is not None and matched_starts[i] > beats[i - 1]["start_sec"] + 0.5:
            beats[i]["start_sec"] = round(matched_starts[i], 3)
            beats[i - 1]["end_sec"] = beats[i]["start_sec"]

    vo_end = max(float(w.get("end") or 0.0) for w in asr_words)
    if beats and vo_end > 0:
        beats[-1]["end_sec"] = round(max(beats[-1]["end_sec"], vo_end + 0.65), 3)

    norm["beats"] = beats
    norm["duration_sec"] = round(max(b["end_sec"] for b in beats), 3)
    norm["meta"] = {**norm.get("meta", {}), "asr_aligned": True, "lead_sec": lead}
    return norm


def build_motion_sfx_events(plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build timed bundled SFX events aligned via each SFX's measured t_hit."""
    norm = validate_and_normalize_plan(plan)
    sfx_cat = bgm_catalog.sfx_catalog()
    by_id = {x["id"]: x for x in (sfx_cat.get("sfx") or [])}

    events: List[Dict[str, Any]] = []
    # Explicit user-provided SFX events
    for ev in norm.get("sfx") or []:
        if not isinstance(ev, dict):
            continue
        asset = str(ev.get("asset") or ev.get("id") or "").strip()
        if not asset:
            continue
        path = bgm_catalog.get_sfx_file_path(asset)
        if not path:
            continue
        stem = os.path.splitext(os.path.basename(path))[0]
        t_hit = float((by_id.get(stem) or {}).get("t_hit") or 0.0)
        raw_t = float(ev.get("at_sec") if ev.get("at_sec") is not None else ev.get("atSec", 0.0))
        events.append({
            "asset": stem,
            "path": path,
            "at_sec": round(max(0.0, raw_t - t_hit), 3),
            "volume": float(ev.get("volume", 0.35)),
        })

    if not norm.get("auto_sfx", AUTO_SFX_DEFAULT):
        return events

    style = norm["style"]
    prev_tone = None
    for idx, b in enumerate(norm["beats"]):
        t0 = float(b["start_sec"])
        tpl = b["template"]
        tone = b.get("tone")

        chosen = None
        vol = 0.28
        if style == "evidence-board":
            chosen = "paper-rustle" if tpl in ("report", "wide", "lineup") else "paper-turn"
            vol = 0.26
        elif style == "glass-ui":
            chosen = "tick" if tpl == "step-card" else "swoosh-soft"
            vol = 0.24
            if tpl == "app-card":
                click_t = t0 + min((b["end_sec"] - t0) * 0.45, 1.0)
                pop_path = bgm_catalog.get_sfx_file_path("pop")
                if pop_path:
                    pop_hit = float((by_id.get("pop") or {}).get("t_hit") or 0.0)
                    events.append({
                        "asset": "pop",
                        "path": pop_path,
                        "at_sec": round(max(0.0, click_t - pop_hit), 3),
                        "volume": 0.30,
                    })
        elif style == "neon-glow":
            is_impact = tpl == "break-card" or (prev_tone and tone and tone != prev_tone)
            chosen = "thump" if is_impact else "whoosh-in"
            vol = 0.32 if is_impact else 0.24
        elif style == "editorial-cutout":
            is_flip = bool(prev_tone and tone and tone != prev_tone)
            if is_flip:
                chosen, vol = "thump", 0.30
            elif tpl in ("diagonal-frame", "curve-band"):
                chosen, vol = "whoosh-in", 0.24
            else:
                chosen, vol = "paper-turn", 0.24

        prev_tone = tone or prev_tone
        if idx == 0 and t0 <= 0.05 and chosen == "whoosh-in":
            continue
        if chosen:
            path = bgm_catalog.get_sfx_file_path(chosen)
            if path:
                t_hit = float((by_id.get(chosen) or {}).get("t_hit") or 0.0)
                events.append({
                    "asset": chosen,
                    "path": path,
                    "at_sec": round(max(0.0, t0 - t_hit), 3),
                    "volume": vol,
                })
    return events


def mix_motion_audio(
    reel_dir: str,
    plan: Dict[str, Any],
    meta: Optional[Dict[str, Any]],
    out_wav: str,
) -> Optional[str]:
    """Mix VO + BGM (bgm_segments or bgm_track) + auto/explicit SFX into a 48kHz stereo WAV."""
    norm = validate_and_normalize_plan(plan)
    dur = float(norm["duration_sec"])
    meta = meta or {}
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"

    vo_path = None
    for ext in (".wav", ".mp3", ".m4a", ".ogg"):
        cand = os.path.join(reel_dir, f"vo{ext}")
        if os.path.isfile(cand):
            vo_path = cand
            break

    bgm_segs = meta.get("bgm_segments") or []
    bgm_track = str(meta.get("bgm_track") or "").strip()
    sfx_events = build_motion_sfx_events(norm)

    if not vo_path and not bgm_segs and not bgm_track and not sfx_events:
        return None

    inputs: List[str] = [
        "-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo",
    ]
    filter_parts: List[str] = ["[0:a]volume=0.0[base]"]
    mix_labels: List[str] = ["[base]"]
    in_idx = 1

    if vo_path:
        inputs.extend(["-i", vo_path])
        filter_parts.append(f"[{in_idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur={dur:.3f},atrim=0:{dur:.3f}[vo]")
        mix_labels.append("[vo]")
        in_idx += 1

    if bgm_segs:
        for s_i, seg in enumerate(bgm_segs):
            tname = os.path.basename(str(seg.get("track") or ""))
            tpath = os.path.join(bgm_catalog.BGM_DIR, tname)
            if not os.path.isfile(tpath):
                continue
            s0 = max(0.0, float(seg.get("start_sec", 0.0)))
            s1 = min(dur, float(seg.get("end_sec", dur)))
            if s1 <= s0:
                continue
            off = max(0.0, float(seg.get("offset_sec", 0.0)))
            vol = float(seg.get("volume", 0.18 if vo_path else 0.30))
            fi = max(0.0, float(seg.get("fade_in_sec", 0.25)))
            fo = max(0.0, float(seg.get("fade_out_sec", 0.4)))
            seg_dur = s1 - s0
            delay_ms = int(round(s0 * 1000))
            inputs.extend(["-ss", f"{off:.3f}", "-t", f"{seg_dur:.3f}", "-i", tpath])
            lbl = f"bgm{s_i}"
            f_chain = [
                "aformat=sample_rates=48000:channel_layouts=stereo",
                f"volume={vol:.4f}",
            ]
            if fi > 0.02:
                f_chain.append(f"afade=t=in:st=0:d={min(fi, seg_dur / 2):.3f}")
            if fo > 0.02:
                f_chain.append(f"afade=t=out:st={max(0.0, seg_dur - fo):.3f}:d={min(fo, seg_dur / 2):.3f}")
            if delay_ms > 0:
                f_chain.append(f"adelay={delay_ms}|{delay_ms}")
            filter_parts.append(f"[{in_idx}:a]{','.join(f_chain)}[{lbl}]")
            mix_labels.append(f"[{lbl}]")
            in_idx += 1
    elif bgm_track:
        tpath = os.path.join(bgm_catalog.BGM_DIR, os.path.basename(bgm_track))
        if os.path.isfile(tpath):
            vol = float(meta.get("bgm_volume") or (0.14 if vo_path else 0.28))
            inputs.extend(["-stream_loop", "-1", "-t", f"{dur:.3f}", "-i", tpath])
            fo = min(1.0, dur * 0.2)
            filter_parts.append(
                f"[{in_idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume={vol:.4f},"
                f"afade=t=out:st={max(0.0, dur - fo):.3f}:d={fo:.3f}[bgm0]"
            )
            mix_labels.append("[bgm0]")
            in_idx += 1

    for e_i, ev in enumerate(sfx_events):
        if ev["at_sec"] >= dur:
            continue
        delay_ms = int(round(ev["at_sec"] * 1000))
        inputs.extend(["-i", ev["path"]])
        lbl = f"sfx{e_i}"
        chain = f"aformat=sample_rates=48000:channel_layouts=stereo,volume={ev['volume']:.3f}"
        if delay_ms > 0:
            chain += f",adelay={delay_ms}|{delay_ms}"
        filter_parts.append(f"[{in_idx}:a]{chain}[{lbl}]")
        mix_labels.append(f"[{lbl}]")
        in_idx += 1

    n_mix = len(mix_labels)
    filter_parts.append(
        f"{''.join(mix_labels)}amix=inputs={n_mix}:duration=first:dropout_transition=0:normalize=0,"
        f"loudnorm=I=-15:TP=-1.5:LRA=11[outa]"
    )
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    cmd = [
        ffmpeg, "-y",
        *inputs,
        "-filter_complex", ";".join(filter_parts),
        "-map", "[outa]",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
        out_wav,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL)
    if proc.returncode != 0 or not os.path.isfile(out_wav):
        raise MotionLaneError(f"Motion audio mix failed: {(proc.stderr or '')[-400:]}")
    return out_wav


def _start_motion_server(reel_dir: Optional[str] = None) -> Tuple[http.server.ThreadingHTTPServer, int]:
    mounts: List[Tuple[str, str]] = [
        ("/viedit-fonts/", VIEDIT_FONTS_DIR),
        ("/vectors/", VECTORS_DIR),
    ]
    if reel_dir and os.path.isdir(reel_dir):
        mounts.append(("/reel-assets/", os.path.abspath(reel_dir)))

    class _MountedHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def translate_path(self, path: str) -> str:
            clean = path.split("?", 1)[0].split("#", 1)[0]
            for prefix, root in mounts:
                if clean.startswith(prefix):
                    rel = os.path.normpath(clean[len(prefix):]).lstrip(os.sep)
                    if rel.startswith(".."):
                        return os.path.join(root, "__forbidden__")
                    return os.path.join(root, rel)
            return super().translate_path(path)

    handler = functools.partial(_MountedHandler, directory=MOTION_LANE_DIR)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, port


def _playwright_launch_kwargs() -> Dict[str, Any]:
    chrome_bin = chrome_overlay_renderer._resolve_chrome_executable()
    args = [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--ignore-gpu-blocklist",
    ]
    if os.environ.get("REELS_MOTION_GPU", "1").strip().lower() not in ("0", "false", "no", "off"):
        args.extend([
            "--use-gl=angle",
            "--use-angle=gl-egl",
            "--enable-gpu-rasterization",
        ])
    kwargs: Dict[str, Any] = {
        "headless": True,
        "args": args,
    }
    if chrome_bin:
        kwargs["executable_path"] = chrome_bin
    return kwargs


@functools.lru_cache(maxsize=4)
def _has_h264_nvenc(ffmpeg_bin: str) -> bool:
    """Return True if the given ffmpeg binary advertises the h264_nvenc encoder."""
    try:
        out = subprocess.check_output(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        return bool(re.search(r"\bh264_nvenc\b", out))
    except Exception:
        return False


def render_motion_stills(
    plan: Dict[str, Any],
    out_dir: str,
    *,
    times: Optional[List[float]] = None,
    contact_sheet: bool = True,
    reel_dir: Optional[str] = None,
    scale: float = 0.5,
) -> Dict[str, Any]:
    """Render fast preview PNG stills (one per beat by default) + tiled contact sheet."""
    norm = validate_and_normalize_plan(plan)
    os.makedirs(out_dir, exist_ok=True)
    if times:
        sample_times = [max(0.0, float(t)) for t in times]
    else:
        # Midpoint of each beat (capped to 9 stills for quick contact sheet)
        beats = norm["beats"]
        sample_times = [
            round(b["start_sec"] + min(0.8, (b["end_sec"] - b["start_sec"]) * 0.55), 2)
            for b in beats[:9]
        ]

    vw = max(180, int(round(norm["width"] * scale)))
    vh = max(320, int(round(norm["height"] * scale)))
    server, port = _start_motion_server(reel_dir=reel_dir)
    stills: List[Dict[str, Any]] = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**_playwright_launch_kwargs())
            try:
                context = browser.new_context(viewport={"width": vw, "height": vh}, device_scale_factor=1)
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="load", timeout=30000)
                page.wait_for_function("() => window.__motionLaneReady === true", timeout=15000)
                page.evaluate("(pl) => window.__initMotionPlan(pl)", norm)

                for i, t_sec in enumerate(sample_times):
                    page.evaluate("(t) => window.__seekTime(t)", t_sec)
                    fname = f"still_{i + 1:02d}_{t_sec:.2f}s.png"
                    fpath = os.path.join(out_dir, fname)
                    page.screenshot(path=fpath, type="png")
                    stills.append({"time_sec": t_sec, "filename": fname, "path": fpath})
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()

    sheet_path = None
    if contact_sheet and stills:
        ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        cols = min(3, len(stills))
        rows = (len(stills) + cols - 1) // cols
        sheet_path = os.path.join(out_dir, "contact_sheet.png")
        in_args: List[str] = []
        for s in stills:
            in_args.extend(["-i", s["path"]])
        if len(stills) == 1:
            shutil.copy2(stills[0]["path"], sheet_path)
        else:
            filt = "".join(f"[{i}:v]" for i in range(len(stills))) + f"concat=n={len(stills)}:v=1:a=0,tile={cols}x{rows}:padding=8:color=0x111111"
            proc = subprocess.run(
                [ffmpeg, "-y", *in_args, "-filter_complex", filt, "-frames:v", "1", sheet_path],
                capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
            )
            if proc.returncode != 0 or not os.path.isfile(sheet_path):
                sheet_path = None

    return {
        "style": norm["style"],
        "stills": stills,
        "contact_sheet": sheet_path,
        "width": vw,
        "height": vh,
    }


def render_motion_video(
    plan: Dict[str, Any],
    out_mp4: str,
    *,
    audio_path: Optional[str] = None,
    scale: float = 1.0,
    reel_dir: Optional[str] = None,
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Render full deterministic MP4 (H.264 High yuv420p + AAC faststart) via Playwright -> FFmpeg."""
    norm = validate_and_normalize_plan(plan)
    spec = MOTION_STYLES.get(norm["style"]) or {"dither": False}
    fps = int(norm["fps"])
    dur = float(norm["duration_sec"])
    total_frames = max(2, int(round(dur * fps)))

    vw = max(180, int(round(norm["width"] * scale)))
    vh = max(320, int(round(norm["height"] * scale)))
    vw -= vw % 2
    vh -= vh % 2

    out_abs = os.path.abspath(out_mp4)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    tmp_out = f"{out_abs}.tmp.mp4"

    frame_fmt = os.environ.get("REELS_MOTION_FRAME_FORMAT", "jpeg").strip().lower()
    if frame_fmt not in ("jpeg", "png"):
        frame_fmt = "jpeg"
    pipe_vcodec = "mjpeg" if frame_fmt == "jpeg" else "png"

    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    use_nvenc = (
        os.environ.get("REELS_MOTION_NVENC", "1").strip().lower() not in ("0", "false", "no", "off")
        and _has_h264_nvenc(ffmpeg)
    )
    ff_cmd: List[str] = [
        ffmpeg, "-y",
        "-f", "image2pipe",
        "-vcodec", pipe_vcodec,
        "-framerate", str(fps),
        "-i", "-",
    ]
    if audio_path and os.path.isfile(audio_path):
        ff_cmd.extend(["-i", audio_path])

    vf_parts = [f"scale={vw}:{vh}"]
    if spec.get("dither"):
        vf_parts.append("noise=alls=2:allf=t")
    vf_parts.append("format=yuv420p")

    vcodec_args = (
        ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "16", "-b:v", "0"]
        if use_nvenc
        else ["-c:v", "libx264", "-profile:v", "high", "-crf", "16", "-preset", "veryfast"]
    )
    ff_cmd.extend([
        "-vf", ",".join(vf_parts),
        *vcodec_args,
        "-r", str(fps),
        "-movflags", "+faststart",
    ])
    if audio_path and os.path.isfile(audio_path):
        ff_cmd.extend(["-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest"])
    else:
        ff_cmd.append("-an")
    ff_cmd.append(tmp_out)

    server, port = _start_motion_server(reel_dir=reel_dir)
    ff_proc: Optional[subprocess.Popen] = None
    try:
        ff_proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        with sync_playwright() as p:
            browser = p.chromium.launch(**_playwright_launch_kwargs())
            try:
                context = browser.new_context(viewport={"width": vw, "height": vh}, device_scale_factor=1)
                page = context.new_page()
                page_errors: List[str] = []
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="load", timeout=30000)
                page.wait_for_function("() => window.__motionLaneReady === true", timeout=15000)
                page.evaluate("(pl) => window.__initMotionPlan(pl)", norm)

                assert ff_proc.stdin is not None
                for frame_idx in range(total_frames):
                    page.evaluate("(i) => window.__seekFrame(i)", frame_idx)
                    frame_bytes = (
                        page.screenshot(type="jpeg", quality=95)
                        if frame_fmt == "jpeg"
                        else page.screenshot(type="png")
                    )
                    ff_proc.stdin.write(frame_bytes)
                    if on_progress and (frame_idx % 10 == 0 or frame_idx == total_frames - 1):
                        pct = 10 + int(82 * (frame_idx + 1) / total_frames)
                        on_progress(pct, "rendering", f"motion_lane ({norm['style']}): frame {frame_idx + 1}/{total_frames}")
                if page_errors:
                    raise MotionLaneError(f"Browser pageerror during render: {page_errors[0]}")
            finally:
                browser.close()

        assert ff_proc.stdin is not None
        ff_proc.stdin.close()
        stderr = (ff_proc.stderr.read() if ff_proc.stderr else b"").decode("utf-8", "replace")
        rc = ff_proc.wait(timeout=120)
        if rc != 0 or not os.path.isfile(tmp_out):
            raise MotionLaneError(f"FFmpeg encode failed (rc={rc}): {stderr[-500:]}")
        os.replace(tmp_out, out_abs)
    finally:
        if ff_proc and ff_proc.poll() is None:
            try:
                ff_proc.kill()
            except Exception:
                pass
        if os.path.isfile(tmp_out):
            try:
                os.remove(tmp_out)
            except Exception:
                pass
        server.shutdown()
        server.server_close()

    qa = qa_motion_plan_and_video(norm, out_abs)
    return {
        "rendered": True,
        "output": out_abs,
        "style": norm["style"],
        "width": vw,
        "height": vh,
        "fps": fps,
        "duration_sec": dur,
        "frames": total_frames,
        "size_bytes": os.path.getsize(out_abs),
        "qa": qa,
    }


def qa_motion_plan_and_video(plan: Dict[str, Any], video_path: Optional[str] = None) -> Dict[str, Any]:
    """Run automated QA checks on a motion_plan and optional rendered MP4."""
    norm = validate_and_normalize_plan(plan)
    checks: List[Dict[str, Any]] = []

    checks.append({
        "check": "duration_limit",
        "ok": norm["duration_sec"] <= 90.0,
        "detail": f"{norm['duration_sec']:.2f}s (max 90s)",
    })
    checks.append({
        "check": "beat_count",
        "ok": len(norm["beats"]) >= 1,
        "detail": f"{len(norm['beats'])} beats",
    })
    if norm["lang"].startswith("ar"):
        checks.append({
            "check": "arabic_rtl",
            "ok": norm["dir"] == "rtl",
            "detail": f"dir={norm['dir']}",
        })

    if video_path and os.path.isfile(video_path):
        ffprobe = shutil.which("ffprobe") or "ffprobe"
        pr = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "stream=codec_type,width,height,r_frame_rate",
             "-show_entries", "format=duration", "-of", "json", video_path],
            capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
        )
        if pr.returncode == 0 and pr.stdout:
            info = json.loads(pr.stdout)
            streams = info.get("streams") or []
            v_streams = [s for s in streams if s.get("codec_type") == "video"]
            a_streams = [s for s in streams if s.get("codec_type") == "audio"]
            checks.append({
                "check": "video_stream",
                "ok": bool(v_streams),
                "detail": f"{v_streams[0].get('width')}x{v_streams[0].get('height')} @ {v_streams[0].get('r_frame_rate')}" if v_streams else "missing",
            })
            checks.append({
                "check": "audio_stream",
                "ok": bool(a_streams),
                "detail": "present" if a_streams else "silent/none",
            })

    return {
        "passed": all(c["ok"] for c in checks if c["check"] != "audio_stream"),
        "checks": checks,
    }
