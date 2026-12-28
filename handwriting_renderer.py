#!/usr/bin/env python3
"""Unified deterministic handwriting renderer (v1) for Reels Studio.

Ink comes from correctly shaped text (Pillow + raqm, so Arabic ligatures,
hamzat al-wasl, and vocalization/tashkeel are exact). The pen path comes
from fontTools glyph outlines, ordered body-before-dots/diacritics per letter
cluster. Ink is revealed only where the pen has travelled (cumulative
swept-disc mask) and snaps to each word's exact ink at word.end.

Timing is driven by explicit per-word start/end times (from voice alignment).
Simulated / auto-allocated timings are explicitly labelled as "simulated" in
metadata so they never masquerade as real voice timings.

Outputs keep the transparent overlay (VP9-alpha WebM, optional ProRes 4444 MOV,
and/or lossless PNG sequence) separate from the composited MP4 / contact-sheet
preview.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps, features

BASE_DIR = Path(__file__).resolve().parent
HANDS_LIB_DIR = str(BASE_DIR / "libraries" / "handwriting" / "hands")
BUNDLED_FONTS_DIR = BASE_DIR / "viedit" / "assets" / "fonts"

DEFAULT_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]
DEFAULT_HAND_PATH = BASE_DIR / "hand-cutout-final.webp"

DEFAULT_HAND_TIP = (252.0, 343.0)
DEFAULT_HAND_SCALE = 0.40
DEFAULT_HAND_ROTATE = -18.0
DEFAULT_CANVAS = (1080, 1920)
DEFAULT_FONT_SIZE = 105
DEFAULT_MARGIN = 70.0
DEFAULT_FPS = 30
DEFAULT_AUTO_SPEED = 950.0
DEFAULT_OVERLAY_FORMAT = "prores"

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_HEX_COLOR_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")
_HAND_EXTS = {".png", ".webp"}

HAND_TINTS: Dict[str, Optional[Tuple[str, str]]] = {
    "none": None,
    "warm": ("#221B15", "#F6F0E2"),   # archival collage sepia duotone (default for taaraf)
    "paper": ("#2C241B", "#EDE3CC"),  # aged newsprint duotone
    "grey": ("#141414", "#F0F0F0"),   # neutral halftone monochrome
}
VALID_HAND_TINTS = tuple(HAND_TINTS.keys())

ALLOWED_SPEC_FIELDS = frozenset({
    "text",
    "words",
    "timings",
    "timing_source",
    "preset",
    "ink",
    "background",
    "dots",
    "canvas",
    "width",
    "height",
    "font_size",
    "margin",
    "fonts",
    "font",
    "hand",
    "no_hand",
    "hand_tip",
    "hand_scale",
    "hand_rotate",
    "hand_tint",
    "fps",
    "duration",
    "brush_radius",
    "auto_speed",
    "allow_auto_timings",
    "audio",
    "include_audio",
    "align_from_reel_vo",
    "overlay_format",
    "export_frames",
    "render_preview_mp4",
    "render_contact_sheet",
    "sample_times",
    "reel_id",
    "scene_id",
    "output_name",
    "channel_id",
    "wait",
})

VALID_OVERLAY_FORMATS = ("webm", "prores", "both", "none")
VALID_TIMING_SOURCES = ("auto", "voice", "simulated")


class HandwritingError(Exception):
    """Structured explicit error raised by the handwriting renderer."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        field: str = "",
        details: Optional[Dict[str, Any]] = None,
    ):
        self.code = str(code or "HANDWRITING_ERROR")
        self.message = str(message)
        self.field = str(field or "")
        self.details = dict(details) if isinstance(details, dict) else {}
        super().__init__(f"{self.code}: {self.message}")

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"code": self.code, "error": self.message, "message": self.message}
        if self.field:
            out["field"] = self.field
        if self.details:
            out["details"] = self.details
        return out


# ---------------------------------------------------------------- styles
@dataclass(frozen=True)
class Style:
    ink: Tuple[int, int, int]
    background: Optional[Tuple[int, int, int]]      # None = transparent preview fallback
    dots: Optional[Tuple[int, int, int]] = None     # dot-grid colour, or None
    hand: bool = True
    hand_tint: str = "none"


PRESETS: Dict[str, Style] = {
    # Per ci_d06e087d4fe7 + ci_24164c34b865: taaraf = red ink + warm hand tint,
    # PurificationJourney = gold ink, doodle_twist = crisp ink-black on clean white,
    # plain = transparent no-hand.
    "taaraf": Style(
        ink=(185, 28, 28),          # #B91C1C editorial crimson
        background=(247, 241, 228), # #F7F1E4 warm archival cream
        dots=(220, 208, 182),       # #DCD0B6
        hand=True,
        hand_tint="warm",
    ),
    "purificationjurney": Style(
        ink=(234, 179, 8),          # #EAB308 warm gold
        background=(18, 24, 32),    # #121820 deep night slate (preview only)
        dots=(30, 41, 59),          # #1E293B
        hand=True,
        hand_tint="none",
    ),
    "purification": Style(
        ink=(234, 179, 8),          # alias for purificationjurney
        background=(18, 24, 32),
        dots=(30, 41, 59),
        hand=True,
        hand_tint="none",
    ),
    "purification_green": Style(
        ink=(8, 84, 64),            # #085440 prototype emerald on cream
        background=(247, 241, 222), # #F7F1DE
        dots=(214, 201, 168),       # #D6C9A8
        hand=True,
        hand_tint="none",
    ),
    "doodle_twist": Style(
        ink=(26, 26, 26),           # #1A1A1A crisp doodle ink
        background=(250, 249, 246), # #FAF9F6 clean whiteboard paper
        dots=(226, 224, 216),       # #E2E0D8
        hand=True,
        hand_tint="none",
    ),
    "plain": Style(
        ink=(20, 20, 20),           # #141414
        background=None,
        dots=None,
        hand=False,
        hand_tint="none",
    ),
}

CHANNEL_PRESET_MAP: Dict[str, str] = {
    "taaraf": "taaraf",
    "purificationjurney": "purificationjurney",
    "doodle_twist": "doodle_twist",
}


def rgb_to_hex(rgb: Optional[Tuple[int, int, int]]) -> Optional[str]:
    if rgb is None:
        return None
    return "#{:02X}{:02X}{:02X}".format(int(rgb[0]), int(rgb[1]), int(rgb[2]))


def parse_color(value: Any, *, field_name: str = "color", allow_transparent: bool = True) -> Optional[Tuple[int, int, int]]:
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            vals = tuple(int(c) for c in value)
            if all(0 <= c <= 255 for c in vals):
                return vals  # type: ignore[return-value]
        except Exception:
            pass
        raise HandwritingError("INVALID_HANDWRITING_SPEC", f"Bad RGB colour {value!r}", field=field_name)
    if not isinstance(value, str):
        raise HandwritingError(
            "INVALID_HANDWRITING_SPEC",
            f"Bad colour {value!r}, expected #rrggbb" + (" or 'transparent'" if allow_transparent else ""),
            field=field_name,
        )
    s = value.strip()
    if allow_transparent and s.lower() in ("transparent", "none"):
        return None
    if not _HEX_COLOR_RE.match(s):
        raise HandwritingError(
            "INVALID_HANDWRITING_SPEC",
            f"Bad colour {value!r}, expected #rrggbb" + (" or 'transparent'" if allow_transparent else ""),
            field=field_name,
        )
    v = s.lstrip("#")
    return (int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16))


def resolve_style(
    preset: Optional[str] = None,
    *,
    ink: Any = None,
    background: Any = "__unset__",
    dots: Any = "__unset__",
    no_hand: bool = False,
    hand_tint: Optional[str] = None,
    channel_id: Optional[str] = None,
) -> Style:
    preset_key = (preset or "").strip().lower()
    if not preset_key:
        cid = (channel_id or "").strip().lower()
        preset_key = CHANNEL_PRESET_MAP.get(cid, "taaraf")
    if preset_key not in PRESETS:
        raise HandwritingError(
            "INVALID_HANDWRITING_SPEC",
            f"Unknown preset {preset!r}; expected one of: {', '.join(sorted(PRESETS))}",
            field="preset",
        )
    base = PRESETS[preset_key]
    resolved_ink = parse_color(ink, field_name="ink", allow_transparent=False) if ink is not None else base.ink
    if resolved_ink is None:
        resolved_ink = base.ink
    if background == "__unset__":
        resolved_bg = base.background
    else:
        resolved_bg = parse_color(background, field_name="background", allow_transparent=True)
    if dots == "__unset__":
        resolved_dots = None if (background != "__unset__" and resolved_bg is None) else base.dots
    else:
        resolved_dots = parse_color(dots, field_name="dots", allow_transparent=True)
    if hand_tint is not None and str(hand_tint).strip() != "":
        resolved_tint = str(hand_tint).strip().lower()
        if resolved_tint not in HAND_TINTS:
            raise HandwritingError(
                "INVALID_HANDWRITING_SPEC",
                f"Invalid hand_tint {hand_tint!r}; expected one of: {', '.join(VALID_HAND_TINTS)}",
                field="hand_tint",
            )
    else:
        resolved_tint = base.hand_tint
    return Style(
        ink=resolved_ink,
        background=resolved_bg,
        dots=resolved_dots,
        hand=bool(base.hand and not no_hand),
        hand_tint=resolved_tint,
    )


def parse_canvas(canvas: Any = None, width: Any = None, height: Any = None) -> Tuple[int, int]:
    if width is not None or height is not None:
        try:
            w = int(width if width is not None else DEFAULT_CANVAS[0])
            h = int(height if height is not None else DEFAULT_CANVAS[1])
            if w < 64 or h < 64 or w > 4096 or h > 4096:
                raise ValueError("out of range")
            return (w, h)
        except Exception:
            raise HandwritingError(
                "INVALID_HANDWRITING_SPEC",
                f"Invalid canvas width/height ({width!r}, {height!r}); expected integers in 64..4096",
                field="canvas",
            )
    if canvas is None or canvas == "":
        return DEFAULT_CANVAS
    if isinstance(canvas, (list, tuple)) and len(canvas) == 2:
        return parse_canvas(width=canvas[0], height=canvas[1])
    if isinstance(canvas, str):
        parts = canvas.strip().lower().split("x")
        if len(parts) == 2:
            return parse_canvas(width=parts[0], height=parts[1])
    raise HandwritingError(
        "INVALID_HANDWRITING_SPEC",
        f"Bad canvas {canvas!r}, expected 'WxH' (e.g. '1080x1920')",
        field="canvas",
    )


def parse_hand_tip(raw: Any, fallback: Tuple[float, float] = DEFAULT_HAND_TIP) -> Tuple[float, float]:
    if raw is None or raw == "":
        return fallback
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        try:
            return (float(raw[0]), float(raw[1]))
        except Exception:
            pass
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",")]
        if len(parts) == 2:
            try:
                return (float(parts[0]), float(parts[1]))
            except Exception:
                pass
    raise HandwritingError(
        "INVALID_HANDWRITING_SPEC",
        f"Bad hand_tip {raw!r}, expected 'x,y' or [x, y]",
        field="hand_tip",
    )


# ---------------------------------------------------------------- fonts
def resolve_default_fonts() -> List[str]:
    """Return installed default Arabic + Latin covering font chain."""
    found: List[str] = []
    # Prefer Noto Naskh Arabic first for Arabic shaping/tashkeel/wasla
    arabic_first = "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf"
    if os.path.isfile(arabic_first):
        found.append(arabic_first)
    # Then a clean Latin covering font
    for cand in (
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if os.path.isfile(cand) and cand not in found:
            found.append(cand)
            break
    return found


def resolve_font_path(font_ref: str) -> str:
    """Resolve an explicit font path or filename from bundled/system font dirs."""
    ref = str(font_ref or "").strip()
    if not ref:
        raise HandwritingError("FONT_NOT_FOUND", "Empty font path", field="fonts")
    if os.path.isabs(ref):
        if os.path.isfile(ref):
            return ref
        raise HandwritingError("FONT_NOT_FOUND", f"Font not found: {ref}", field="fonts")
    if ".." in Path(ref).parts:
        raise HandwritingError("FONT_NOT_FOUND", f"Invalid relative font path: {ref}", field="fonts")
    # Search relative to bundled fonts and common system font folders
    search_dirs = [
        BUNDLED_FONTS_DIR,
        Path("/usr/share/fonts/truetype/noto"),
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/truetype/liberation"),
        BASE_DIR,
    ]
    for root in search_dirs:
        cand = root / ref
        if cand.is_file():
            return str(cand)
    raise HandwritingError("FONT_NOT_FOUND", f"Font not found: {ref}", field="fonts")


def list_available_fonts() -> List[Dict[str, str]]:
    """List verified Arabic and Latin TTF/OTF fonts available on the server."""
    entries: List[Dict[str, str]] = []
    seen: set[str] = set()
    preferred = [
        ("NotoNaskhArabic-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf", "arabic"),
        ("NotoNaskhArabic-Bold.ttf", "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Bold.ttf", "arabic"),
        ("NotoSansArabic-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf", "arabic"),
        ("NotoSansArabic-Bold.ttf", "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf", "arabic"),
        ("NotoSans-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", "latin"),
        ("NotoSans-Bold.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf", "latin"),
        ("LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "latin"),
        ("LiberationSerif-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf", "latin"),
    ]
    for name, path, script in preferred:
        if os.path.isfile(path) and path not in seen:
            seen.add(path)
            entries.append({"name": name, "path": path, "script": script})
    if BUNDLED_FONTS_DIR.is_dir():
        for fp in sorted(BUNDLED_FONTS_DIR.iterdir()):
            if fp.suffix.lower() in (".ttf", ".otf") and str(fp) not in seen:
                seen.add(str(fp))
                entries.append({"name": fp.name, "path": str(fp), "script": "bundled"})
    return entries


class PolyPen(BasePen):
    """Flatten glyph outlines to polylines."""

    def __init__(self, glyph_set):
        super().__init__(glyph_set)
        self.contours: List[List[Tuple[float, float]]] = []
        self._cur: Optional[List[Tuple[float, float]]] = None
        self._start: Optional[Tuple[float, float]] = None

    def _moveTo(self, p):
        self._cur, self._start = [p], p

    def _lineTo(self, p):
        if self._cur is not None:
            self._cur.append(p)

    def _curveToOne(self, p1, p2, p3, n=12):
        if not self._cur:
            return
        p0 = self._cur[-1]
        for i in range(1, n + 1):
            t, mt = i / n, 1 - i / n
            self._cur.append((
                mt**3 * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t**3 * p3[0],
                mt**3 * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t**3 * p3[1],
            ))

    def _qCurveToOne(self, p1, p2, n=12):
        if not self._cur:
            return
        p0 = self._cur[-1]
        for i in range(1, n + 1):
            t, mt = i / n, 1 - i / n
            self._cur.append((
                mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0],
                mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1],
            ))

    def _closePath(self):
        if self._cur:
            if self._cur[-1] != self._start and self._start is not None:
                self._cur.append(self._start)
            self.contours.append(self._cur)
        self._cur = None

    def _endPath(self):
        if self._cur:
            self.contours.append(self._cur)
        self._cur = None


class FontFace:
    def __init__(self, path: str, size: int):
        if not Path(path).is_file():
            raise HandwritingError("FONT_NOT_FOUND", f"Font not found: {path}", field="fonts")
        self.path, self.size = path, int(size)
        self.pil = ImageFont.truetype(path, self.size)
        self.tt = TTFont(path)
        self.cmap = self.tt.getBestCmap() or {}
        self.glyph_set = self.tt.getGlyphSet()
        self.scale = self.size / self.tt["head"].unitsPerEm
        self.forms = self._gsub_forms()      # {'init': {glyph: glyph}, ...}
        self._contour_cache: Dict[str, List[List[Tuple[float, float]]]] = {}

    def _gsub_forms(self) -> Dict[str, Dict[str, str]]:
        forms: Dict[str, Dict[str, str]] = {}
        if "GSUB" not in self.tt:
            return forms
        gsub = self.tt["GSUB"].table
        if not gsub or not getattr(gsub, "FeatureList", None):
            return forms
        for rec in gsub.FeatureList.FeatureRecord:
            if rec.FeatureTag not in ("init", "medi", "fina"):
                continue
            mapping = forms.setdefault(rec.FeatureTag, {})
            for li in rec.Feature.LookupListIndex:
                lookup = gsub.LookupList.Lookup[li]
                if lookup.LookupType != 1:   # single substitution only
                    continue
                for sub in lookup.SubTable:
                    mapping.update(getattr(sub, "mapping", {}) or {})
        return forms

    def covers(self, text: str) -> bool:
        return all(ch.isspace() or ch in "\u200c\u200d" or ord(ch) in self.cmap for ch in text)

    def advance(self, glyph: str) -> float:
        return self.tt["hmtx"][glyph][0] * self.scale

    def contours(self, glyph: str) -> List[List[Tuple[float, float]]]:
        """Raw outline contours in font units."""
        if glyph not in self._contour_cache:
            pen = PolyPen(self.glyph_set)
            try:
                self.glyph_set[glyph].draw(pen)
            except Exception:
                pen.contours = []
            self._contour_cache[glyph] = [c for c in pen.contours if len(c) >= 3]
        return self._contour_cache[glyph]

    def shaped_glyph(self, base: str, prev_joins: bool, next_joins: bool) -> str:
        glyph = self.cmap[ord(base)]
        form = (
            "medi" if prev_joins and next_joins else
            "init" if next_joins else
            "fina" if prev_joins else None
        )
        if form:
            glyph = self.forms.get(form, {}).get(glyph, glyph)
        return glyph

    def joins(self, base: str) -> Tuple[bool, bool]:
        """(joins to previous letter, joins to next letter), from GSUB forms."""
        glyph = self.cmap.get(ord(base))
        if glyph is None:
            return False, False
        return (
            glyph in self.forms.get("fina", {}) or glyph in self.forms.get("medi", {}),
            glyph in self.forms.get("init", {}) or glyph in self.forms.get("medi", {}),
        )


def choose_font(fonts: List[FontFace], text: str, direction: str) -> FontFace:
    candidates = [f for f in fonts if f.covers(text)]
    if not candidates:
        missing = sorted({
            ch for ch in text
            if not ch.isspace() and ch not in "\u200c\u200d" and all(ord(ch) not in f.cmap for f in fonts)
        })
        codepoints = [f"U+{ord(ch):04X}" for ch in missing]
        raise HandwritingError(
            "GLYPH_NOT_COVERED",
            f"No supplied font covers {text!r}; missing glyphs: "
            + ", ".join(f"{ch!r} U+{ord(ch):04X}" for ch in missing)
            + " — supply a covering font via 'fonts' / --font",
            field="fonts",
            details={"missing_glyphs": codepoints, "text": text},
        )
    exemplar = "\u0627" if direction == "rtl" else "A"
    candidates.sort(key=lambda f: ord(exemplar) not in f.cmap)
    return candidates[0]


# ---------------------------------------------------------------- text model
RTL_RANGES = ((0x0590, 0x08FF), (0xFB1D, 0xFDFF), (0xFE70, 0xFEFF))


def is_rtl_char(ch: str) -> bool:
    code = ord(ch)
    return any(lo <= code <= hi for lo, hi in RTL_RANGES)


def direction_of(text: str) -> str:
    """Direction of the first strong character (digits/punct are weak)."""
    for ch in text:
        if is_rtl_char(ch):
            return "rtl"
        if ch.isalpha():
            return "ltr"
    return "ltr"


def split_runs(token: str) -> List[Tuple[str, str]]:
    """Split a token into (text, direction) script runs; marks stay attached."""
    runs: List[List[str]] = []
    for ch in token:
        if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me"):
            if runs:
                runs[-1][0] += ch
                continue
        direction = "rtl" if is_rtl_char(ch) else "ltr"
        if runs and runs[-1][1] == direction:
            runs[-1][0] += ch
        else:
            runs.append([ch, direction])
    return [(t, d) for t, d in runs]


def clusters(run_text: str) -> List[Tuple[str, List[str]]]:
    """(base, [combining marks]) per letter cluster, in logical order."""
    out: List[Tuple[str, List[str]]] = []
    for ch in run_text:
        if out and (
            unicodedata.combining(ch)
            or unicodedata.category(ch) in ("Mn", "Me")
            or ch in "\u200c\u200d"
        ):
            out[-1][1].append(ch)
        else:
            out.append((ch, []))
    return out


@dataclass
class Run:
    text: str
    direction: str
    font: FontFace
    width: float
    x: float = 0.0
    baseline: float = 0.0
    ink_bbox: Optional[Tuple[int, int, int, int]] = None
    contours: List[List[Tuple[float, float]]] = field(default_factory=list)   # writing order


@dataclass
class Word:
    text: str
    runs: List[Run]
    line: int = 0
    start: Optional[float] = None
    end: Optional[float] = None
    mask: Optional[Image.Image] = None                 # this word's ink

    @property
    def width(self) -> float:
        return sum(r.width for r in self.runs)

    @property
    def contours(self) -> List[List[Tuple[float, float]]]:
        return [c for r in self.runs for c in r.contours]


# ---------------------------------------------------------------- layout
def layout(
    text: str,
    fonts: List[FontFace],
    canvas: Tuple[int, int],
    size: int,
    margin: float,
    warnings: List[str],
    *,
    build_ink: bool = True,
) -> Tuple[List[Word], Optional[Image.Image]]:
    """Wrap, place words (logical order along the line direction), build ink+paths.

    Not full UAX#9: line direction is the first strong character and words
    follow logical order along it; each run keeps its own direction.
    """
    width, height = canvas
    max_width = width - 2 * margin
    if max_width <= 0 or (height - 2 * margin) <= 0:
        raise HandwritingError(
            "TEXT_OVERFLOW",
            f"Margin {margin}px leaves no drawable area inside canvas {width}x{height}",
            field="margin",
        )
    space = 0.34 * size

    paragraphs = []
    for para in text.split("\n"):
        tokens = para.split()
        if not tokens:
            continue
        words = []
        for token in tokens:
            runs = []
            for run_text, run_dir in split_runs(token):
                font = choose_font(fonts, run_text, run_dir)
                runs.append(Run(run_text, run_dir, font, font.pil.getlength(run_text)))
            word = Word(token, runs)
            if word.width > max_width:
                raise HandwritingError(
                    "TEXT_OVERFLOW",
                    f"Word {token!r} is {word.width:.0f}px wide, over the "
                    f"{max_width:.0f}px line width — reduce font_size or widen canvas",
                    field="font_size",
                )
            words.append(word)
        lines, cur, cur_w = [], [], 0.0
        for word in words:
            extra = word.width if not cur else space + word.width
            if cur and cur_w + extra > max_width:
                lines.append(cur)
                cur, cur_w = [word], word.width
            else:
                cur.append(word)
                cur_w += extra
        if cur:
            lines.append(cur)
        paragraphs.append((direction_of(para), lines))

    all_lines = [(d, line) for d, lines in paragraphs for line in lines]
    if not all_lines:
        raise HandwritingError("EMPTY_TEXT", "No text to render", field="text")
    ascent = max(f.pil.getmetrics()[0] for f in fonts)
    descent = max(f.pil.getmetrics()[1] for f in fonts)
    line_height = max(1.8 * size, (ascent + descent) * 1.12)
    block_h = line_height * len(all_lines)
    if block_h > height - 2 * margin:
        raise HandwritingError(
            "TEXT_OVERFLOW",
            f"{len(all_lines)} lines need {block_h:.0f}px, canvas allows "
            f"{height - 2 * margin:.0f}px — reduce font_size or enlarge canvas",
            field="font_size",
        )
    first_baseline = (height - block_h) / 2 + ascent

    ink = Image.new("L", canvas, 0) if build_ink else None
    words_out: List[Word] = []
    for li, (line_dir, line) in enumerate(all_lines):
        baseline = first_baseline + li * line_height
        line_w = sum(w.width for w in line) + space * (len(line) - 1)
        cursor = (width + line_w) / 2 if line_dir == "rtl" else (width - line_w) / 2

        def strong(word: Word) -> Optional[str]:
            for ch in word.text:
                if is_rtl_char(ch) and ch.isalpha():
                    return "rtl"
                if ch.isalpha():
                    return "ltr"
            return None

        units: List[List[Any]] = []
        for word in line:
            s = strong(word)
            if units and (s is None or units[-1][0] in (None, s)):
                if units[-1][0] is None and s is not None and len(units[-1][1]) > 1:
                    units.append([s, [word]])   # leading weak words stay separate
                else:
                    units[-1][0] = units[-1][0] or s
                    units[-1][1].append(word)
            else:
                units.append([s, [word]])

        placed: List[Tuple[Word, float]] = []
        for unit_dir, unit_words in units:
            unit_w = sum(w.width for w in unit_words) + space * (len(unit_words) - 1)
            if line_dir == "rtl":
                unit_x = cursor - unit_w
                cursor = unit_x - space
            else:
                unit_x = cursor
                cursor += unit_w + space
            inner = unit_dir or line_dir
            inner_cursor = unit_x + unit_w if inner == "rtl" else unit_x
            for word in unit_words:
                if inner == "rtl":
                    word_x = inner_cursor - word.width
                    inner_cursor = word_x - space
                else:
                    word_x = inner_cursor
                    inner_cursor += word.width + space
                placed.append((word, word_x))

        for word, word_x in placed:
            word.line = li
            if build_ink and ink is not None:
                word.mask = Image.new("L", canvas, 0)
            run_cursor = word_x + word.width if line_dir == "rtl" else word_x
            for run in word.runs:
                if line_dir == "rtl":
                    run.x = run_cursor - run.width
                    run_cursor = run.x
                else:
                    run.x = run_cursor
                    run_cursor += run.width
                run.baseline = baseline
                if build_ink and ink is not None:
                    _draw_run_ink(run, word, ink)
                    run.contours = _run_path(run, warnings)
            words_out.append(word)
    return words_out, ink


def _draw_run_ink(run: Run, word: Word, ink: Image.Image) -> None:
    layer = Image.new("L", ink.size, 0)
    ImageDraw.Draw(layer).text(
        (run.x, run.baseline),
        run.text,
        font=run.font.pil,
        fill=255,
        anchor="ls",
        direction=run.direction,
    )
    run.ink_bbox = layer.getbbox()
    if word.mask is not None:
        word.mask = ImageChops.lighter(word.mask, layer)
    ink.paste(ImageChops.lighter(ink, layer), (0, 0))


# ---------------------------------------------------------------- pen paths
def _area(pts: Sequence[Tuple[float, float]]) -> float:
    return abs(
        sum(
            pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
            for i in range(len(pts))
        )
    ) / 2.0


def _length(pts: Sequence[Tuple[float, float]]) -> float:
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def _resample(pts: List[Tuple[float, float]], step: float = 3.0) -> List[Tuple[float, float]]:
    if len(pts) < 2:
        return pts
    out = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        n = max(1, int(math.dist(a, b) / step))
        out += [
            (a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)
            for k in range(1, n + 1)
        ]
    return out


def _run_path(run: Run, warnings: List[str]) -> List[List[Tuple[float, float]]]:
    """Outline contours in writing order, aligned to the shaped ink bbox."""
    font = run.font
    cls = clusters(run.text)
    rtl = run.direction == "rtl"
    cursor = run.x + run.width if rtl else run.x
    ordered: List[List[Tuple[float, float]]] = []
    prev_point: Optional[Tuple[float, float]] = None

    for i, (base, marks) in enumerate(cls):
        if base.isspace():
            cursor += (-1 if rtl else 1) * font.pil.getlength(base)
            continue
        prev_joins = next_joins = False
        if rtl:
            joins_prev, joins_next = font.joins(base)
            if i > 0:
                prev_joins = joins_prev and font.joins(cls[i - 1][0])[1]
            if i + 1 < len(cls):
                next_joins = joins_next and font.joins(cls[i + 1][0])[0]
        glyph = font.shaped_glyph(base, prev_joins, next_joins)
        adv = font.advance(glyph)
        origin = cursor - adv if rtl else cursor
        cursor += -adv if rtl else adv

        def place(raw, dx: float = 0.0, dy: float = 0.0):
            return [
                (origin + px * font.scale + dx, run.baseline - py * font.scale + dy)
                for px, py in raw
            ]

        base_contours = [place(c) for c in font.contours(glyph)]
        if not base_contours:
            continue
        body = max(base_contours, key=_area)
        rest = [c for c in base_contours if c is not body]
        body_cx = (min(p[0] for p in body) + max(p[0] for p in body)) / 2.0
        above = 0
        for mark in marks:
            if mark in "\u200c\u200d" or ord(mark) not in font.cmap:
                continue
            for raw in font.contours(font.cmap[ord(mark)]):
                pts = place(raw)
                cx = (min(p[0] for p in pts) + max(p[0] for p in pts)) / 2.0
                dy = 0.0
                if max(p[1] for p in pts) < run.baseline - 0.25 * font.size:
                    dy = -0.42 * font.size * above
                    above += 1
                rest.append([(x + body_cx - cx, y + dy) for x, y in pts])
        for contour in [body] + sorted(rest, key=_area, reverse=True):
            contour = _resample(contour)
            if _length(contour) < 1:
                continue
            start = (
                min(range(len(contour)), key=lambda k: math.dist(contour[k], prev_point))
                if prev_point
                else (max if rtl else min)(range(len(contour)), key=lambda k: contour[k][0])
            )
            contour = contour[start:] + contour[1:start + 1]
            ordered.append(contour)
            prev_point = contour[-1]

    if not ordered:
        if run.ink_bbox:
            warnings.append(f"no outline path for {run.text!r}; using ink-box sweep")
            x0, y0, x1, y1 = run.ink_bbox
            y = (y0 + y1) / 2.0
            pts = [(x1, y), (x0, y)] if rtl else [(x0, y), (x1, y)]
            return [_resample(pts)]
        return []

    if run.ink_bbox:
        px = [p[0] for c in ordered for p in c]
        path_w = max(px) - min(px)
        ink_w = run.ink_bbox[2] - run.ink_bbox[0]
        if path_w > 1:
            sx = min(1.33, max(0.75, ink_w / path_w))
            min_px = min(px)
            ordered = [
                [(run.ink_bbox[0] + (x - min_px) * sx, y) for x, y in c]
                for c in ordered
            ]
    return ordered


# ---------------------------------------------------------------- timeline
@dataclass
class Segment:
    kind: str                 # 'draw' or 'move'
    points: List[Tuple[float, float]]
    t0: float
    t1: float
    cum: List[float] = field(default_factory=list)

    def __post_init__(self):
        self.cum = [0.0]
        for a, b in zip(self.points, self.points[1:]):
            self.cum.append(self.cum[-1] + math.dist(a, b))

    @property
    def length(self) -> float:
        return self.cum[-1]

    def point_at(self, frac: float) -> Tuple[float, float]:
        target = min(1.0, max(0.0, frac)) * self.length
        for i in range(1, len(self.cum)):
            if target <= self.cum[i] or i == len(self.cum) - 1:
                seg = self.cum[i] - self.cum[i - 1] or 1.0
                f = (target - self.cum[i - 1]) / seg
                a, b = self.points[i - 1], self.points[i]
                return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
        return self.points[-1]

    def sub_points(self, f0: float, f1: float) -> List[Tuple[float, float]]:
        steps = max(2, int(self.length * (f1 - f0) / 3) + 1)
        return [self.point_at(f0 + (f1 - f0) * k / steps) for k in range(steps + 1)]


def word_path_length(word: Word) -> float:
    total, prev = 0.0, None
    for contour in word.contours:
        if prev:
            total += 0.45 * math.dist(prev, contour[0]) + 8.0
        total += _length(contour)
        prev = contour[-1]
    return total


def normalize_explicit_timings(raw: Any) -> Optional[List[Dict[str, Any]]]:
    if raw is None:
        return None
    if isinstance(raw, dict) and "words" in raw:
        raw = raw["words"]
    if not isinstance(raw, list):
        raise HandwritingError(
            "TIMING_INVALID",
            "Word timings must be a list of {word, start, end} objects",
            field="words",
        )
    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise HandwritingError(
                "TIMING_INVALID",
                f"Timing entry #{idx} must be an object with word/start/end",
                field="words",
            )
        w = item.get("word", item.get("text"))
        s_raw = item.get("start", item.get("t0"))
        e_raw = item.get("end", item.get("t1"))
        if not isinstance(w, str) or not w.strip():
            raise HandwritingError(
                "TIMING_INVALID",
                f"Timing entry #{idx} is missing non-empty 'word'",
                field="words",
            )
        try:
            s_val = float(s_raw)
            e_val = float(e_raw)
        except Exception:
            raise HandwritingError(
                "TIMING_INVALID",
                f"Timing entry #{idx} ({w!r}) has non-numeric start/end ({s_raw!r}, {e_raw!r})",
                field="words",
            )
        if not (math.isfinite(s_val) and math.isfinite(e_val)):
            raise HandwritingError(
                "TIMING_INVALID",
                f"Timing entry #{idx} ({w!r}) has non-finite start/end",
                field="words",
            )
        out.append({"word": w, "start": s_val, "end": e_val})
    return out


def assign_timings(
    words: List[Word],
    explicit: Optional[List[Dict[str, Any]]],
    duration: Optional[float],
    auto_speed: float,
) -> float:
    """Explicit voice timings win; otherwise allocate by path length."""
    if explicit is not None:
        if len(explicit) != len(words):
            raise HandwritingError(
                "TIMING_COUNT_MISMATCH",
                f"Timings cover {len(explicit)} words but text has {len(words)} words",
                field="words",
                details={"timing_count": len(explicit), "text_word_count": len(words)},
            )
        for idx, (word, timing) in enumerate(zip(words, explicit)):
            if timing["word"] != word.text:
                raise HandwritingError(
                    "TIMING_WORD_MISMATCH",
                    f"Timing word #{idx} ({timing['word']!r}) does not match text word {word.text!r}",
                    field="words",
                    details={"index": idx, "timing_word": timing["word"], "text_word": word.text},
                )
            word.start, word.end = float(timing["start"]), float(timing["end"])
            if word.start < 0 or word.end <= word.start:
                raise HandwritingError(
                    "TIMING_INVALID",
                    f"Bad timing for {word.text!r}: {word.start}..{word.end}",
                    field="words",
                )
        for a, b in zip(words, words[1:]):
            if b.start < a.end:  # type: ignore[operator]
                raise HandwritingError(
                    "TIMING_OVERLAP",
                    f"Timings overlap or go backwards: {a.text!r} ends {a.end}, {b.text!r} starts {b.start}",
                    field="words",
                )
        total = float(duration) if duration is not None else float(words[-1].end) + 0.7  # type: ignore[arg-type]
        if total < float(words[-1].end):  # type: ignore[arg-type]
            raise HandwritingError(
                "DURATION_TOO_SHORT",
                f"Duration {total:.3f}s ends before the last word timing ({words[-1].end:.3f}s)",
                field="duration",
            )
        return total

    lead, gap, hold = 0.35, 0.22, 0.7
    weights = [word_path_length(w) + 40.0 for w in words]
    if duration is not None:
        writing = float(duration) - lead - hold - gap * (len(words) - 1)
        if writing <= 0:
            raise HandwritingError(
                "DURATION_TOO_SHORT",
                f"Duration {duration}s is too short for {len(words)} words",
                field="duration",
            )
        wsum = sum(weights) or 1.0
        spans = [writing * w / wsum for w in weights]
    else:
        speed = max(50.0, float(auto_speed or DEFAULT_AUTO_SPEED))
        spans = [max(0.25, w / speed) for w in weights]
    t = lead
    for word, span in zip(words, spans):
        word.start, word.end = t, t + span
        t = word.end + gap
    return float(duration) if duration is not None else float(words[-1].end) + hold  # type: ignore[arg-type]


def align_text_to_asr_words(
    text: str,
    asr_words: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Align verified (vocalized) text words to ASR word timings.

    ASR supplies timing ONLY — display words ALWAYS come verbatim from `text`.
    Guarantees strictly monotonic, non-overlapping [start, end] per word.
    """
    import caption_asr

    text_words = [w for line in (text or "").split("\n") for w in line.split() if w.strip()]
    if not text_words:
        raise HandwritingError("EMPTY_TEXT", "No text to align against ASR", field="text")

    timed: List[caption_asr.TimedWord] = []
    for item in asr_words or []:
        if not isinstance(item, dict):
            continue
        w = str(item.get("word") or item.get("text") or "").strip()
        try:
            s = float(item.get("start"))
            e = float(item.get("end"))
        except Exception:
            continue
        if w and math.isfinite(s) and math.isfinite(e) and e > s >= 0:
            timed.append(caption_asr.TimedWord(text=w, start=s, end=e))

    if not timed:
        raise HandwritingError(
            "ASR_ALIGNMENT_FAILED",
            "No valid ASR word timings available to align text against voiceover",
            field="align_from_reel_vo",
        )

    warnings: List[str] = []
    if len(timed) != len(text_words):
        warnings.append(
            f"ASR_WORD_COUNT_DIFF: verified text has {len(text_words)} words vs {len(timed)} ASR words; aligned by sequence preserving verified text."
        )

    spans = caption_asr.align(text_words, timed)
    aligned: List[Dict[str, Any]] = []
    prev_end = 0.0
    for idx, (word, (s, e)) in enumerate(zip(text_words, spans)):
        start = max(prev_end, float(s))
        end = max(start + 0.05, float(e))
        # If there is a tiny overlap from rounding, pull next start cleanly to prev_end
        aligned.append({
            "word": word,
            "start": round(start, 4),
            "end": round(end, 4),
        })
        prev_end = aligned[-1]["end"]
    return aligned, warnings


def build_segments(words: List[Word]) -> List[Segment]:
    segments: List[Segment] = []
    for word in words:
        items = []            # (kind, points, weight)
        prev = None
        for contour in word.contours:
            if prev:
                move = [prev, contour[0]]
                items.append(("move", move, 0.45 * _length(move) + 8.0))
            items.append(("draw", contour, _length(contour)))
            prev = contour[-1]
        total = sum(w for _, _, w in items) or 1.0
        t = float(word.start or 0.0)
        word_span = float((word.end or t) - t)
        for kind, points, weight in items:
            span = word_span * weight / total
            segments.append(Segment(kind, points, t, t + span))
            t += span
    return segments


def ease(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def pen_state(
    t: float,
    words: List[Word],
    segments: List[Segment],
    duration: float,
) -> Tuple[Optional[Tuple[float, float]], float, float]:
    """Return (tip_xy or None, lift 0..1, opacity 0..1) at time t.

    Smoothly fades hand opacity in on entry and out on exit so the hand never
    abruptly pops or clips harshly at the canvas edge.
    """
    first, last = words[0], words[-1]
    first_pt = first.contours[0][0] if first.contours else (0.0, 0.0)
    last_pt = last.contours[-1][-1] if last.contours else (0.0, 0.0)

    first_start = float(first.start or 0.0)
    last_end = float(last.end or 0.0)

    if t < first_start:
        f = ease(t / first_start) if first_start > 0 else 1.0
        opacity = min(1.0, max(0.0, f * 1.35))
        return (
            (first_pt[0] + 80.0 * (1.0 - f), first_pt[1] + 280.0 * (1.0 - f)),
            1.0 - f,
            opacity,
        )

    for seg in segments:
        if seg.t0 <= t <= seg.t1:
            frac = (t - seg.t0) / (seg.t1 - seg.t0) if seg.t1 > seg.t0 else 1.0
            lift = 0.55 * math.sin(math.pi * frac) if seg.kind == "move" else 0.0
            return seg.point_at(frac), lift, 1.0

    for a, b in zip(words, words[1:]):
        a_end = float(a.end or 0.0)
        b_start = float(b.start or 0.0)
        if a_end < t < b_start:
            f = ease((t - a_end) / (b_start - a_end))
            pa = a.contours[-1][-1] if a.contours else (0.0, 0.0)
            pb = b.contours[0][0] if b.contours else (0.0, 0.0)
            return (
                (
                    pa[0] + (pb[0] - pa[0]) * f,
                    pa[1] + (pb[1] - pa[1]) * f - math.sin(math.pi * f) * 60.0,
                ),
                math.sin(math.pi * f),
                1.0,
            )

    if t > last_end:
        exit_span = min(0.6, max(0.01, duration - last_end))
        if t < last_end + exit_span:
            f = ease((t - last_end) / exit_span)
            opacity = max(0.0, min(1.0, 1.0 - f))
            return (
                (last_pt[0] + 120.0 * f, last_pt[1] + 300.0 * f),
                f,
                opacity,
            )

    return None, 0.0, 0.0


# ---------------------------------------------------------------- hand registry & asset
def _hands_root(hands_dir: Optional[str] = None) -> Path:
    return Path(hands_dir or HANDS_LIB_DIR)


def list_hand_assets(hands_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    root = _hands_root(hands_dir)
    if not root.is_dir():
        return []
    out: List[Dict[str, Any]] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        mpath = entry / "manifest.json"
        if not mpath.is_file():
            continue
        try:
            data = json.loads(mpath.read_text(encoding="utf-8"))
        except Exception:
            continue
        asset_name = str(data.get("asset") or "")
        asset_path = entry / asset_name if asset_name else None
        if asset_path and asset_path.is_file():
            data["asset_path"] = str(asset_path)
            data["size_bytes"] = asset_path.stat().st_size
            out.append(data)
    return out


def register_hand_asset(
    slug: str,
    *,
    image_bytes: Optional[bytes] = None,
    file_path: Optional[str] = None,
    filename: Optional[str] = None,
    name: Optional[str] = None,
    tip: Tuple[float, float] = DEFAULT_HAND_TIP,
    scale: float = DEFAULT_HAND_SCALE,
    rotate: float = DEFAULT_HAND_ROTATE,
    set_default: bool = False,
    hands_dir: Optional[str] = None,
) -> Dict[str, Any]:
    clean_slug = str(slug or "").strip().lower()
    if not _SLUG_RE.match(clean_slug):
        raise HandwritingError(
            "HAND_ASSET_INVALID",
            f"Invalid hand slug {slug!r}; must match ^[a-z0-9][a-z0-9_-]{{0,63}}$",
            field="slug",
        )
    if image_bytes is None:
        if not file_path or not os.path.isfile(file_path):
            raise HandwritingError(
                "HAND_ASSET_NOT_FOUND",
                f"Hand asset file not found: {file_path!r}",
                field="file_path",
            )
        image_bytes = Path(file_path).read_bytes()
        filename = filename or os.path.basename(file_path)

    if not image_bytes:
        raise HandwritingError("HAND_ASSET_INVALID", "Uploaded hand asset is empty", field="file")

    try:
        with Image.open(io.BytesIO(image_bytes)) as im:
            im.load()
            has_alpha_band = "A" in im.getbands()
            rgba = im.convert("RGBA")
            w, h = rgba.size
            alpha_extrema = rgba.getchannel("A").getextrema()
            src_fmt = (im.format or "").upper()
    except Exception as exc:
        raise HandwritingError(
            "HAND_ASSET_INVALID",
            f"Could not decode hand asset image: {exc}",
            field="file",
        ) from exc

    # A hand cutout MUST have transparent pixels (otherwise it covers ink with a solid box).
    if not has_alpha_band or alpha_extrema[0] >= 250:
        raise HandwritingError(
            "HAND_ASSET_NO_ALPHA",
            "Hand asset must have an alpha channel with transparent background pixels (PNG or WebP cutout).",
            field="file",
        )

    tip_x, tip_y = float(tip[0]), float(tip[1])
    if not (0.0 <= tip_x <= w and 0.0 <= tip_y <= h):
        raise HandwritingError(
            "HAND_ASSET_INVALID",
            f"Tip coordinates ({tip_x}, {tip_y}) are outside image dimensions {w}x{h}",
            field="hand_tip",
        )
    scale_f = float(scale)
    if not (0.05 <= scale_f <= 4.0):
        raise HandwritingError("HAND_ASSET_INVALID", f"hand_scale {scale_f} out of range 0.05..4.0", field="scale")

    ext = Path(filename or "").suffix.lower()
    if ext not in _HAND_EXTS:
        ext = ".webp" if src_fmt == "WEBP" else ".png"

    root = _hands_root(hands_dir)
    dest_dir = root / clean_slug
    dest_dir.mkdir(parents=True, exist_ok=True)
    asset_fname = f"{clean_slug}{ext}"
    asset_path = dest_dir / asset_fname
    asset_path.write_bytes(image_bytes)

    existing_hands = list_hand_assets(hands_dir=str(root))
    is_default = bool(set_default) or (len(existing_hands) == 0)

    if is_default:
        for other in existing_hands:
            if other["slug"] == clean_slug:
                continue
            if other.get("is_default"):
                other_mpath = root / other["slug"] / "manifest.json"
                other_data = dict(other)
                other_data.pop("asset_path", None)
                other_data.pop("size_bytes", None)
                other_data["is_default"] = False
                other_mpath.write_text(json.dumps(other_data, ensure_ascii=False, indent=2), encoding="utf-8")

    now = datetime.now(timezone.utc).isoformat()
    manifest = {
        "slug": clean_slug,
        "name": str(name or clean_slug),
        "asset": asset_fname,
        "width": w,
        "height": h,
        "tip": [tip_x, tip_y],
        "scale": scale_f,
        "rotate": float(rotate),
        "alpha_verified": True,
        "alpha_min": int(alpha_extrema[0]),
        "alpha_max": int(alpha_extrema[1]),
        "sha256": hashlib.sha256(image_bytes).hexdigest(),
        "is_default": is_default,
        "updated_at": now,
    }
    mpath = dest_dir / "manifest.json"
    if mpath.is_file():
        try:
            prev = json.loads(mpath.read_text(encoding="utf-8"))
            manifest["created_at"] = prev.get("created_at") or now
        except Exception:
            manifest["created_at"] = now
    else:
        manifest["created_at"] = now

    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    out = dict(manifest)
    out["asset_path"] = str(asset_path)
    out["size_bytes"] = len(image_bytes)
    return out


def resolve_hand_asset(
    hand_ref: Optional[str],
    *,
    hands_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve a hand asset by slug, absolute path, or registered default."""
    root = _hands_root(hands_dir)
    ref = str(hand_ref or "").strip()

    if ref:
        # 1. Exact registered slug
        clean_slug = ref.lower()
        if _SLUG_RE.match(clean_slug):
            mpath = root / clean_slug / "manifest.json"
            if mpath.is_file():
                data = json.loads(mpath.read_text(encoding="utf-8"))
                apath = root / clean_slug / str(data.get("asset") or "")
                if apath.is_file():
                    data["asset_path"] = str(apath)
                    return data
        # 2. Explicit file path on disk
        if os.path.isfile(ref):
            return {
                "slug": Path(ref).stem,
                "asset_path": os.path.abspath(ref),
                "tip": list(DEFAULT_HAND_TIP),
                "scale": DEFAULT_HAND_SCALE,
                "rotate": DEFAULT_HAND_ROTATE,
            }
        raise HandwritingError(
            "HAND_ASSET_NOT_FOUND",
            f"Hand asset {ref!r} not found. Upload a calibrated cutout via POST /reels/api/handwriting/hands (MCP: upload_handwriting_hand) or pass no_hand=true.",
            field="hand",
        )

    # No explicit ref: check registered hands (default first, then hand-cutout-final, then first available)
    registered = list_hand_assets(hands_dir=str(root))
    for item in registered:
        if item.get("is_default"):
            return item
    for preferred_slug in ("default", "hand-cutout-final"):
        for item in registered:
            if item.get("slug") == preferred_slug:
                return item
    if registered:
        return registered[0]

    # Legacy fallback beside module only if using default hands_dir
    if hands_dir is None and DEFAULT_HAND_PATH.is_file():
        return {
            "slug": "hand-cutout-final",
            "asset_path": str(DEFAULT_HAND_PATH),
            "tip": list(DEFAULT_HAND_TIP),
            "scale": DEFAULT_HAND_SCALE,
            "rotate": DEFAULT_HAND_ROTATE,
        }

    raise HandwritingError(
        "HAND_ASSET_NOT_FOUND",
        "No calibrated hand cutout asset is registered on the server yet. "
        "Upload hand-cutout-final.webp via POST /reels/api/handwriting/hands (MCP: upload_handwriting_hand) "
        "with tip=(252,343), scale=0.40, rotate=-18, or pass no_hand=true.",
        field="hand",
    )


def apply_hand_tint(img: Image.Image, tint: str = "none") -> Image.Image:
    """Apply duotone/grayscale collage tint to an RGBA hand cutout, preserving exact alpha.

    Autocontrast is computed strictly over visible cutout pixels (alpha > 16) so
    transparent background pixels never skew the tonal range.
    """
    key = str(tint or "none").strip().lower()
    if key not in HAND_TINTS:
        raise HandwritingError(
            "INVALID_HANDWRITING_SPEC",
            f"Invalid hand_tint {tint!r}; expected one of: {', '.join(VALID_HAND_TINTS)}",
            field="hand_tint",
        )
    palette = HAND_TINTS[key]
    if palette is None:
        return img
    rgba = img.convert("RGBA")
    alpha = rgba.getchannel("A")
    gray_img = rgba.convert("RGB").convert("L")
    a_arr = np.asarray(alpha)
    g_arr = np.asarray(gray_img, dtype=np.float32)
    vis = a_arr > 16
    if int(vis.sum()) >= 16:
        lo, hi = np.percentile(g_arr[vis], [1.0, 99.0])
        if hi > lo + 1.0:
            stretched = np.clip((g_arr - lo) * (255.0 / (hi - lo)), 0.0, 255.0).astype(np.uint8)
            gray_img = Image.fromarray(stretched, mode="L")
        else:
            gray_img = ImageOps.autocontrast(gray_img)
    else:
        gray_img = ImageOps.autocontrast(gray_img)
    colored = ImageOps.colorize(gray_img, black=palette[0], white=palette[1]).convert("RGBA")
    colored.putalpha(alpha)
    return colored


class Hand:
    def __init__(
        self,
        path: str,
        tip: Tuple[float, float],
        scale: float,
        rotate: float,
        tint: str = "none",
    ):
        if not Path(path).is_file():
            raise HandwritingError("HAND_ASSET_NOT_FOUND", f"Hand asset not found: {path}", field="hand")
        self.tint = str(tint or "none").strip().lower()
        img = Image.open(path).convert("RGBA")
        if rotate:
            img = img.rotate(rotate, resample=Image.BICUBIC, center=tip)
        img = img.resize(
            (max(1, int(img.width * scale)), max(1, int(img.height * scale))),
            Image.LANCZOS,
        )
        # Apply duotone tint after resampling so every visible pixel stays strictly on the palette ramp
        img = apply_hand_tint(img, self.tint)
        self.tip = (tip[0] * scale, tip[1] * scale)
        arr = np.asarray(img).astype(np.float32)
        fade_from = int(img.height * 0.84)      # soften the cropped sleeve edge
        if fade_from < img.height:
            arr[fade_from:, :, 3] *= np.linspace(1.0, 0.0, img.height - fade_from)[:, None]
        self.img = Image.fromarray(arr.astype(np.uint8))
        alpha = self.img.split()[3].point(lambda v: int(v * 0.32))
        self.shadow = Image.new("RGBA", self.img.size, (60, 45, 25, 0))
        self.shadow.putalpha(alpha)
        self.shadow = self.shadow.filter(ImageFilter.GaussianBlur(12))

    @staticmethod
    def _scale_alpha(layer: Image.Image, opacity: float) -> Image.Image:
        if opacity >= 0.999:
            return layer
        out = layer.copy()
        a = out.split()[3].point(lambda v: int(round(v * opacity)))
        out.putalpha(a)
        return out

    def paste(self, frame: Image.Image, tip: Tuple[float, float], lift: float, opacity: float = 1.0) -> None:
        if opacity <= 0.001:
            return
        for base_layer, dx, dy in (
            (self.shadow, 14.0 + 30.0 * lift, 22.0 + 40.0 * lift),
            (self.img, -8.0 * lift, -14.0 * lift),
        ):
            layer = self._scale_alpha(base_layer, opacity)
            x = int(tip[0] - self.tip[0] + dx)
            y = int(tip[1] - self.tip[1] + dy)
            box = (
                max(0, x),
                max(0, y),
                min(frame.width, x + layer.width),
                min(frame.height, y + layer.height),
            )
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            crop = layer.crop((box[0] - x, box[1] - y, box[2] - x, box[3] - y))
            frame.alpha_composite(crop, (box[0], box[1]))


# ---------------------------------------------------------------- rendering helpers
def background_image(canvas: Tuple[int, int], style: Style) -> Image.Image:
    bg = style.background or (247, 241, 222)   # preview fallback only
    img = Image.new("RGBA", canvas, bg + (255,))
    if style.dots:
        d = ImageDraw.Draw(img)
        for x in range(45, canvas[0], 54):
            for y in range(45, canvas[1], 54):
                d.ellipse([x - 2.2, y - 2.2, x + 2.2, y + 2.2], fill=style.dots + (255,))
    return img


def _contact_sheet(samples: Dict[int, Tuple[float, Image.Image]], path: str) -> None:
    items = [samples[k] for k in sorted(samples)]
    if not items:
        return
    cols = 4
    rows = math.ceil(len(items) / cols)
    tw = 480
    th = max(64, int(items[0][1].height * tw / max(1, items[0][1].width)))
    sheet = Image.new("RGB", (cols * tw, rows * th), (255, 255, 255))
    label_font = None
    for fpath in (
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if os.path.isfile(fpath):
            try:
                label_font = ImageFont.truetype(fpath, 22)
                break
            except Exception:
                pass
    if label_font is None:
        label_font = ImageFont.load_default()
    for i, (t, img) in enumerate(items):
        x, y = (i % cols) * tw, (i // cols) * th
        sheet.paste(img.resize((tw, th), Image.LANCZOS), (x, y))
        d = ImageDraw.Draw(sheet)
        d.rectangle([x + 8, y + 8, x + 102, y + 40], fill=(0, 0, 0))
        d.text((x + 14, y + 12), f"{t:.2f}s", font=label_font, fill=(255, 255, 255))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path)


def verify_overlay_alpha(video_path: str, *, sample_time: float = 0.0) -> Dict[str, Any]:
    """Decode one frame from a rendered overlay video and confirm true alpha channel."""
    decoder = ["-c:v", "libvpx-vp9"] if video_path.lower().endswith(".webm") else []
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        *decoder,
        "-ss", f"{max(0.0, float(sample_time)):.3f}",
        "-i", video_path,
        "-frames:v", "1",
        "-f", "image2pipe", "-vcodec", "png", "-pix_fmt", "rgba", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0 or not proc.stdout:
        raise HandwritingError(
            "OVERLAY_ALPHA_MISSING",
            f"Could not decode alpha frame from {os.path.basename(video_path)}: {(proc.stderr or b'').decode('utf-8', 'replace')[:300]}",
        )
    frame = Image.open(io.BytesIO(proc.stdout)).convert("RGBA")
    alpha = frame.getchannel("A")
    a_min, a_max = alpha.getextrema()
    corners = [
        int(alpha.getpixel((0, 0))),
        int(alpha.getpixel((frame.width - 1, 0))),
        int(alpha.getpixel((0, frame.height - 1))),
        int(alpha.getpixel((frame.width - 1, frame.height - 1))),
    ]
    transparent_ok = min(corners) == 0 and a_min == 0
    if not transparent_ok:
        raise HandwritingError(
            "OVERLAY_ALPHA_MISSING",
            f"Rendered overlay {os.path.basename(video_path)} lacks transparent background (alpha_min={a_min}, corners={corners})",
        )
    is_webm = video_path.lower().endswith(".webm")
    out_stats: Dict[str, Any] = {
        "alpha_verified": True,
        "alpha_min": int(a_min),
        "alpha_max": int(a_max),
        "corner_alphas": corners,
    }
    if is_webm:
        out_stats["alpha_mode"] = "1"
        out_stats["ffmpeg_decode_note"] = (
            "VP9 alpha is stored in the Matroska alpha_mode=1 side channel; "
            "pass '-c:v libvpx-vp9' before '-i' when decoding/compositing in ffmpeg "
            "(or use default overlay_format='prores' for native yuva444p10le alpha)."
        )
    return out_stats


def _check_ffmpeg_capabilities() -> Dict[str, Any]:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {"ok": False, "path": None, "libvpx_vp9": False, "prores_ks": False}
    try:
        proc = subprocess.run([ffmpeg_bin, "-encoders"], capture_output=True, text=True, timeout=10)
        out = proc.stdout or ""
        return {
            "ok": True,
            "path": ffmpeg_bin,
            "libvpx_vp9": "libvpx-vp9" in out,
            "prores_ks": "prores_ks" in out,
        }
    except Exception as exc:
        return {"ok": False, "path": ffmpeg_bin, "error": str(exc), "libvpx_vp9": False, "prores_ks": False}


def get_handwriting_guide(hands_dir: Optional[str] = None) -> Dict[str, Any]:
    """Return full capability/usage guide, presets, dependencies, fonts, and registered hands."""
    import PIL
    import fontTools

    deps = {
        "python": sys.version.split()[0],
        "pillow": {"ok": True, "version": PIL.__version__},
        "raqm": bool(features.check("raqm")),
        "fonttools": {"ok": True, "version": fontTools.__version__},
        "numpy": {"ok": True, "version": np.__version__},
        "ffmpeg": _check_ffmpeg_capabilities(),
    }
    ok = bool(deps["raqm"] and deps["ffmpeg"].get("ok") and deps["ffmpeg"].get("libvpx_vp9"))
    presets_info = {
        name: {
            "ink": rgb_to_hex(st.ink),
            "background": rgb_to_hex(st.background) or "transparent",
            "dots": rgb_to_hex(st.dots),
            "hand": st.hand,
            "hand_tint": st.hand_tint,
        }
        for name, st in PRESETS.items()
    }
    tints_info = {
        k: ({"black": v[0], "white": v[1]} if v is not None else None)
        for k, v in HAND_TINTS.items()
    }
    return {
        "ok": ok,
        "version": "1.1",
        "dependencies": deps,
        "defaults": {
            "canvas": f"{DEFAULT_CANVAS[0]}x{DEFAULT_CANVAS[1]}",
            "font_size": DEFAULT_FONT_SIZE,
            "margin": DEFAULT_MARGIN,
            "fps": DEFAULT_FPS,
            "overlay_format": DEFAULT_OVERLAY_FORMAT,
            "hand_tip": list(DEFAULT_HAND_TIP),
            "hand_scale": DEFAULT_HAND_SCALE,
            "hand_rotate": DEFAULT_HAND_ROTATE,
            "hand_tint_by_preset": {name: st.hand_tint for name, st in PRESETS.items()},
        },
        "presets": presets_info,
        "hand_tints": tints_info,
        "channel_preset_map": dict(CHANNEL_PRESET_MAP),
        "default_fonts": resolve_default_fonts(),
        "available_fonts": list_available_fonts(),
        "registered_hands": list_hand_assets(hands_dir=hands_dir),
        "hand_upload_dir": str(_hands_root(hands_dir)),
        "endpoints": {
            "guide": "GET /reels/api/handwriting/guide",
            "list_hands": "GET /reels/api/handwriting/hands",
            "upload_hand": "POST /reels/api/handwriting/hands (multipart file or JSON data_base64)",
            "validate": "POST /reels/api/handwriting/validate",
            "preview": "POST /reels/api/handwriting/preview",
            "render": "POST /reels/api/handwriting/render",
            "files": "GET /reels/files/handwriting/{job_id}/{file_name}",
        },
        "mcp_tools": [
            "get_handwriting_guide",
            "list_handwriting_hands",
            "upload_handwriting_hand",
            "validate_handwriting_spec",
            "preview_handwriting",
            "render_handwriting",
        ],
        "error_codes": [
            "INVALID_HANDWRITING_SPEC",
            "EMPTY_TEXT",
            "RAQM_UNAVAILABLE",
            "FONT_NOT_FOUND",
            "GLYPH_NOT_COVERED",
            "TEXT_OVERFLOW",
            "TIMING_COUNT_MISMATCH",
            "TIMING_WORD_MISMATCH",
            "TIMING_INVALID",
            "TIMING_OVERLAP",
            "DURATION_TOO_SHORT",
            "HAND_ASSET_NOT_FOUND",
            "HAND_ASSET_INVALID",
            "HAND_ASSET_NO_ALPHA",
            "AUDIO_NOT_FOUND",
            "ASR_ALIGNMENT_FAILED",
            "OVERLAY_ALPHA_MISSING",
            "FFMPEG_FAILED",
        ],
        "known_limits": [
            "Pen path follows glyph outline perimeters (body before dots/diacritics), not natural centreline stroke order.",
            "Bidi handling covers Arabic/Latin/digit mixes via strong-direction grouping, not full UAX#9 nested embeddings.",
            "VP9-alpha WebM stores alpha as a side channel; decode with `-c:v libvpx-vp9` in ffmpeg (both viedit and motion_lane already do).",
            "Simulated/auto-allocated timings are test-only and tagged timing_source='simulated' in meta.json; production reels must pass voice-aligned word timings or align_from_reel_vo=true.",
        ],
    }


# ---------------------------------------------------------------- spec validation & execution
def _prepare_spec(
    raw_spec: Dict[str, Any],
    *,
    hands_dir: Optional[str] = None,
    default_preset: Optional[str] = None,
    build_ink: bool = True,
) -> Dict[str, Any]:
    """Validate and resolve a handwriting spec; raises HandwritingError on first fatal error
    or collects all spec errors when called through validate_handwriting_spec."""
    if not isinstance(raw_spec, dict):
        raise HandwritingError("INVALID_HANDWRITING_SPEC", "Spec body must be a JSON object")

    unknown = sorted(k for k in raw_spec.keys() if k not in ALLOWED_SPEC_FIELDS)
    if unknown:
        raise HandwritingError(
            "INVALID_HANDWRITING_SPEC",
            f"Unknown field(s): {', '.join(unknown)}",
            field=unknown[0],
            details={"unknown_fields": unknown},
        )

    explicit_raw = raw_spec.get("words") if "words" in raw_spec else raw_spec.get("timings")
    explicit = normalize_explicit_timings(explicit_raw)

    text = raw_spec.get("text")
    if text is None and explicit:
        text = " ".join(w["word"] for w in explicit)
    if not isinstance(text, str) or not text.strip():
        raise HandwritingError("EMPTY_TEXT", "Non-empty 'text' (or 'words' with text) is required", field="text")

    if any(is_rtl_char(ch) for ch in text) and not features.check("raqm"):
        raise HandwritingError(
            "RAQM_UNAVAILABLE",
            "Pillow lacks raqm support; Arabic shaping and vocalization cannot be rendered safely",
            field="text",
        )

    canvas = parse_canvas(raw_spec.get("canvas"), raw_spec.get("width"), raw_spec.get("height"))

    try:
        font_size = int(raw_spec.get("font_size") if raw_spec.get("font_size") is not None else DEFAULT_FONT_SIZE)
    except Exception:
        raise HandwritingError("INVALID_HANDWRITING_SPEC", "font_size must be an integer", field="font_size")
    if not (12 <= font_size <= 600):
        raise HandwritingError("INVALID_HANDWRITING_SPEC", f"font_size {font_size} out of range 12..600", field="font_size")

    try:
        margin = float(raw_spec.get("margin") if raw_spec.get("margin") is not None else DEFAULT_MARGIN)
    except Exception:
        raise HandwritingError("INVALID_HANDWRITING_SPEC", "margin must be a number", field="margin")
    if margin < 0:
        raise HandwritingError("INVALID_HANDWRITING_SPEC", "margin must be >= 0", field="margin")

    try:
        fps = int(raw_spec.get("fps") if raw_spec.get("fps") is not None else DEFAULT_FPS)
    except Exception:
        raise HandwritingError("INVALID_HANDWRITING_SPEC", "fps must be an integer", field="fps")
    if not (1 <= fps <= 60):
        raise HandwritingError("INVALID_HANDWRITING_SPEC", f"fps {fps} out of range 1..60", field="fps")

    duration_raw = raw_spec.get("duration")
    duration: Optional[float] = None
    if duration_raw is not None:
        try:
            duration = float(duration_raw)
        except Exception:
            raise HandwritingError("INVALID_HANDWRITING_SPEC", "duration must be a number", field="duration")
        if not math.isfinite(duration) or duration <= 0:
            raise HandwritingError("INVALID_HANDWRITING_SPEC", "duration must be > 0", field="duration")

    try:
        auto_speed = float(raw_spec.get("auto_speed") if raw_spec.get("auto_speed") is not None else DEFAULT_AUTO_SPEED)
    except Exception:
        raise HandwritingError("INVALID_HANDWRITING_SPEC", "auto_speed must be a number", field="auto_speed")
    if auto_speed <= 0:
        raise HandwritingError("INVALID_HANDWRITING_SPEC", "auto_speed must be > 0", field="auto_speed")

    try:
        brush_radius = float(raw_spec.get("brush_radius") or 0.0)
    except Exception:
        raise HandwritingError("INVALID_HANDWRITING_SPEC", "brush_radius must be a number", field="brush_radius")
    if brush_radius < 0:
        raise HandwritingError("INVALID_HANDWRITING_SPEC", "brush_radius must be >= 0", field="brush_radius")
    resolved_brush = brush_radius if brush_radius > 0 else max(6.0, font_size * 0.12)

    timing_source = str(raw_spec.get("timing_source") or "auto").strip().lower()
    if timing_source not in VALID_TIMING_SOURCES:
        raise HandwritingError(
            "INVALID_HANDWRITING_SPEC",
            f"Invalid timing_source {timing_source!r}; expected one of: {', '.join(VALID_TIMING_SOURCES)}",
            field="timing_source",
        )

    overlay_format = str(raw_spec.get("overlay_format") or DEFAULT_OVERLAY_FORMAT).strip().lower()
    if overlay_format not in VALID_OVERLAY_FORMATS:
        raise HandwritingError(
            "INVALID_HANDWRITING_SPEC",
            f"Invalid overlay_format {overlay_format!r}; expected one of: {', '.join(VALID_OVERLAY_FORMATS)}",
            field="overlay_format",
        )

    preset_name = raw_spec.get("preset") or default_preset
    style = resolve_style(
        preset_name,
        ink=raw_spec.get("ink"),
        background=raw_spec["background"] if "background" in raw_spec else "__unset__",
        dots=raw_spec["dots"] if "dots" in raw_spec else "__unset__",
        no_hand=bool(raw_spec.get("no_hand", False)),
        hand_tint=raw_spec.get("hand_tint"),
        channel_id=raw_spec.get("channel_id"),
    )
    resolved_preset = (preset_name or CHANNEL_PRESET_MAP.get(str(raw_spec.get("channel_id") or "").lower(), "taaraf")).strip().lower()

    # Fonts
    raw_fonts = raw_spec.get("fonts")
    if raw_fonts is None and raw_spec.get("font") is not None:
        raw_fonts = [raw_spec["font"]] if isinstance(raw_spec["font"], str) else raw_spec["font"]
    if raw_fonts is not None:
        if isinstance(raw_fonts, str):
            raw_fonts = [raw_fonts]
        if not isinstance(raw_fonts, list) or not raw_fonts:
            raise HandwritingError("FONT_NOT_FOUND", "'fonts' must be a non-empty list of font paths or names", field="fonts")
        font_paths = [resolve_font_path(str(p)) for p in raw_fonts]
    else:
        font_paths = resolve_default_fonts()
        if not font_paths:
            raise HandwritingError("FONT_NOT_FOUND", "No default fonts found on server; supply 'fonts'", field="fonts")

    fonts = [FontFace(p, font_size) for p in font_paths]

    # Audio file validation
    audio_path = raw_spec.get("audio")
    if audio_path is not None and str(audio_path).strip():
        audio_path = str(audio_path).strip()
        if not os.path.isfile(audio_path):
            raise HandwritingError("AUDIO_NOT_FOUND", f"Audio file not found: {audio_path}", field="audio")
    else:
        audio_path = None

    # Hand asset validation
    hand_info: Optional[Dict[str, Any]] = None
    if style.hand:
        hand_info = resolve_hand_asset(raw_spec.get("hand"), hands_dir=hands_dir)
        base_tip = tuple(hand_info.get("tip") or DEFAULT_HAND_TIP)
        tip = parse_hand_tip(raw_spec.get("hand_tip"), fallback=(float(base_tip[0]), float(base_tip[1])))
        scale = float(raw_spec["hand_scale"]) if raw_spec.get("hand_scale") is not None else float(hand_info.get("scale", DEFAULT_HAND_SCALE))
        rotate = float(raw_spec["hand_rotate"]) if raw_spec.get("hand_rotate") is not None else float(hand_info.get("rotate", DEFAULT_HAND_ROTATE))
        if not (0.05 <= scale <= 4.0):
            raise HandwritingError("INVALID_HANDWRITING_SPEC", f"hand_scale {scale} out of range 0.05..4.0", field="hand_scale")
        hand_info = {
            **hand_info,
            "tip": [tip[0], tip[1]],
            "scale": scale,
            "rotate": rotate,
            "tint": style.hand_tint,
        }

    warnings: List[str] = []
    words, ink = layout(text, fonts, canvas, font_size, margin, warnings, build_ink=build_ink)

    # Timings & honest timing_source labelling
    if explicit is not None:
        final_source = "voice" if timing_source == "auto" else timing_source
    else:
        final_source = "simulated"
        warnings.append(
            "AUTO_TIMINGS_SIMULATED: no explicit voice word timings supplied; timings were auto-allocated by path length (test-only)."
        )

    total_duration = assign_timings(words, explicit, duration, auto_speed)

    return {
        "text": text,
        "words": words,
        "ink": ink,
        "fonts": fonts,
        "font_paths": font_paths,
        "canvas": canvas,
        "font_size": font_size,
        "margin": margin,
        "fps": fps,
        "duration": total_duration,
        "brush_radius": resolved_brush,
        "timing_source": final_source,
        "preset": resolved_preset,
        "style": style,
        "hand_info": hand_info,
        "audio_path": audio_path,
        "overlay_format": overlay_format,
        "export_frames": bool(raw_spec.get("export_frames", False)),
        "render_preview_mp4": bool(raw_spec.get("render_preview_mp4", True)),
        "render_contact_sheet": bool(raw_spec.get("render_contact_sheet", True)),
        "sample_times": raw_spec.get("sample_times"),
        "warnings": warnings,
    }


def validate_handwriting_spec(
    raw_spec: Dict[str, Any],
    *,
    hands_dir: Optional[str] = None,
    default_preset: Optional[str] = None,
) -> Dict[str, Any]:
    """Zero-render preflight validation returning structured {ok, errors, warnings, resolved}."""
    try:
        prep = _prepare_spec(raw_spec, hands_dir=hands_dir, default_preset=default_preset, build_ink=False)
    except HandwritingError as exc:
        return {
            "ok": False,
            "errors": [exc.to_dict()],
            "warnings": [],
        }

    return {
        "ok": True,
        "errors": [],
        "warnings": prep["warnings"],
        "resolved": {
            "text": prep["text"],
            "word_count": len(prep["words"]),
            "line_count": (max((w.line for w in prep["words"]), default=0) + 1),
            "canvas": list(prep["canvas"]),
            "font_size": prep["font_size"],
            "margin": prep["margin"],
            "fps": prep["fps"],
            "duration": round(prep["duration"], 3),
            "timing_source": prep["timing_source"],
            "preset": prep["preset"],
            "ink": rgb_to_hex(prep["style"].ink),
            "preview_background": rgb_to_hex(prep["style"].background) or "transparent",
            "fonts": prep["font_paths"],
            "hand": (
                {
                    "slug": prep["hand_info"]["slug"],
                    "asset": prep["hand_info"]["asset_path"],
                    "tip": prep["hand_info"]["tip"],
                    "scale": prep["hand_info"]["scale"],
                    "rotate": prep["hand_info"]["rotate"],
                    "tint": prep["hand_info"]["tint"],
                }
                if prep["hand_info"]
                else None
            ),
            "overlay_format": prep["overlay_format"],
            "audio": prep["audio_path"],
            "words": [
                {
                    "word": w.text,
                    "start": round(float(w.start or 0.0), 3),
                    "end": round(float(w.end or 0.0), 3),
                    "line": w.line,
                    "direction": direction_of(w.text),
                }
                for w in prep["words"]
            ],
        },
    }


def _select_sample_indices(n_frames: int, fps: int, sample_times: Optional[Sequence[float]] = None) -> set[int]:
    if sample_times:
        out: set[int] = set()
        for t in sample_times:
            try:
                idx = max(0, min(n_frames - 1, int(round(float(t) * fps))))
                out.add(idx)
            except Exception:
                pass
        if out:
            return out
    return {
        int(round(f * (n_frames - 1)))
        for f in (0.08, 0.22, 0.36, 0.50, 0.64, 0.78, 0.90, 0.99)
    }


def render_core(
    words: List[Word],
    ink: Image.Image,
    segments: List[Segment],
    duration: float,
    canvas: Tuple[int, int],
    fps: int,
    style: Style,
    hand: Optional[Hand],
    brush_radius: float,
    outputs: Dict[str, Optional[str]],
    audio: Optional[str],
    *,
    sample_times: Optional[Sequence[float]] = None,
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    n_frames = max(2, int(round(duration * fps)))
    reveal = Image.new("L", canvas, 0)
    snapped: set[int] = set()
    prev_t = 0.0
    bg = background_image(canvas, style)
    samples: Dict[int, Tuple[float, Image.Image]] = {}
    sample_idx = _select_sample_indices(n_frames, fps, sample_times=sample_times)

    need_video = bool(outputs.get("mp4") or outputs.get("webm") or outputs.get("mov") or outputs.get("frames_dir"))
    procs: Dict[str, subprocess.Popen] = {}
    if outputs.get("mp4"):
        Path(outputs["mp4"]).parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{canvas[0]}x{canvas[1]}", "-r", str(fps), "-i", "-",
        ]
        if audio:
            cmd += ["-i", audio, "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "160k", "-af", "apad"]
        if (canvas[0] % 2) or (canvas[1] % 2):
            cmd += ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
        cmd += [
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17",
            "-preset", "medium", "-t", str(duration),
            "-movflags", "+faststart", outputs["mp4"],
        ]
        procs["mp4"] = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    if outputs.get("webm"):
        Path(outputs["webm"]).parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "rgba",
            "-s", f"{canvas[0]}x{canvas[1]}", "-r", str(fps), "-i", "-",
            "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0",
            "-crf", "30", "-cpu-used", "4", "-auto-alt-ref", "0",
            outputs["webm"],
        ]
        procs["webm"] = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    if outputs.get("mov"):
        Path(outputs["mov"]).parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "rgba",
            "-s", f"{canvas[0]}x{canvas[1]}", "-r", str(fps), "-i", "-",
            "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le",
            outputs["mov"],
        ]
        procs["mov"] = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    if outputs.get("frames_dir"):
        Path(outputs["frames_dir"]).mkdir(parents=True, exist_ok=True)

    ink_arr = np.asarray(ink)
    last_reported_pct = -1
    for fi in range(n_frames):
        t = fi / fps
        stamp = ImageDraw.Draw(reveal)
        r = brush_radius
        for seg in segments:
            if seg.kind != "draw" or seg.t1 <= prev_t or seg.t0 > t:
                continue
            span = seg.t1 - seg.t0 or 1.0
            f0 = min(1.0, max(0.0, (prev_t - seg.t0) / span))
            f1 = min(1.0, max(0.0, (t - seg.t0) / span))
            if f1 <= f0 and fi > 0:
                continue
            for x, y in seg.sub_points(f0, max(f1, f0 + 0.001)):
                stamp.ellipse([x - r, y - r, x + r, y + r], fill=255)
        for wi, word in enumerate(words):
            if word.end is not None and t >= word.end and wi not in snapped:
                if word.mask is not None:
                    reveal = ImageChops.lighter(reveal, word.mask)
                snapped.add(wi)
        prev_t = t

        if not need_video and fi not in sample_idx:
            continue

        alpha = np.minimum(ink_arr, np.asarray(reveal))
        overlay = Image.new("RGBA", canvas, style.ink + (255,))
        overlay.putalpha(Image.fromarray(alpha))
        tip, lift, opacity = pen_state(t, words, segments, duration)
        if hand and tip and opacity > 0.001:
            hand.paste(overlay, tip, lift, opacity=opacity)

        if outputs.get("frames_dir"):
            overlay.save(Path(outputs["frames_dir"]) / f"f{fi:04d}.png")
        raw_rgba = overlay.tobytes() if ("webm" in procs or "mov" in procs) else None
        try:
            if "webm" in procs and raw_rgba is not None:
                procs["webm"].stdin.write(raw_rgba)  # type: ignore[union-attr]
            if "mov" in procs and raw_rgba is not None:
                procs["mov"].stdin.write(raw_rgba)   # type: ignore[union-attr]

            preview = None
            if "mp4" in procs or (outputs.get("contact_sheet") and fi in sample_idx):
                preview = bg.copy()
                preview.alpha_composite(overlay)
            if "mp4" in procs and preview is not None:
                procs["mp4"].stdin.write(preview.convert("RGB").tobytes())  # type: ignore[union-attr]
        except BrokenPipeError as exc:
            err_parts = []
            for pname, p in procs.items():
                try:
                    if p.stdin:
                        p.stdin.close()
                except Exception:
                    pass
                err_txt = p.stderr.read().decode("utf-8", "replace").strip() if p.stderr else ""
                rc = p.wait()
                if rc != 0 or err_txt:
                    err_parts.append(f"{pname}(rc={rc}): {err_txt[:300]}")
            raise HandwritingError(
                "FFMPEG_FAILED",
                "ffmpeg pipe closed early: " + ("; ".join(err_parts) or str(exc)),
            ) from exc
        if fi in sample_idx:
            samples[fi] = (t, (preview or bg.copy()).convert("RGB"))

        if on_progress:
            pct = int(5 + 85 * (fi + 1) / n_frames)
            if pct >= last_reported_pct + 5 or fi == n_frames - 1:
                last_reported_pct = pct
                on_progress(pct, "rendering", f"Frame {fi + 1}/{n_frames}")

    for name, proc in procs.items():
        if proc.stdin:
            proc.stdin.close()
        stderr_data = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise HandwritingError(
                "FFMPEG_FAILED",
                f"ffmpeg failed writing {name} output (rc={rc}): {stderr_data.strip()[:300]}",
            )

    if outputs.get("contact_sheet"):
        _contact_sheet(samples, outputs["contact_sheet"])

    return {
        "frames": n_frames,
        "duration": round(duration, 3),
        "fps": fps,
        "sample_times": [round(samples[k][0], 3) for k in sorted(samples)],
    }


def _build_meta(prep: Dict[str, Any], render_res: Dict[str, Any], outputs: Dict[str, Optional[str]], alpha_stats: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    hand_info = prep["hand_info"]
    return {
        "ok": True,
        "text": prep["text"],
        "timing_source": prep["timing_source"],
        "preset": prep["preset"],
        "ink": rgb_to_hex(prep["style"].ink),
        "canvas": list(prep["canvas"]),
        "font_size": prep["font_size"],
        "margin": prep["margin"],
        "overlay": "transparent",
        "preview_background": rgb_to_hex(prep["style"].background) or "transparent",
        "fonts": prep["font_paths"],
        "brush_radius": prep["brush_radius"],
        "hand": (
            {
                "slug": hand_info["slug"],
                "asset": hand_info["asset_path"],
                "tip": hand_info["tip"],
                "scale": hand_info["scale"],
                "rotate": hand_info["rotate"],
                "tint": hand_info.get("tint", "none"),
            }
            if hand_info
            else None
        ),
        "words": [
            {
                "word": w.text,
                "start": round(float(w.start or 0.0), 3),
                "end": round(float(w.end or 0.0), 3),
                "line": w.line,
                "direction": direction_of(w.text),
                "path_length": round(word_path_length(w), 1),
            }
            for w in prep["words"]
        ],
        "warnings": prep["warnings"],
        "alpha_verified": bool(alpha_stats and alpha_stats.get("alpha_verified")),
        **({"alpha_stats": alpha_stats} if alpha_stats else {}),
        **render_res,
        "outputs": {k: v for k, v in outputs.items() if v},
    }


def preview_handwriting_spec(
    raw_spec: Dict[str, Any],
    *,
    output_dir: str,
    hands_dir: Optional[str] = None,
    default_preset: Optional[str] = None,
    file_prefix: str = "",
) -> Dict[str, Any]:
    """Fast candidate contact-sheet preview (zero video encoding, read-only on reels)."""
    prep = _prepare_spec(raw_spec, hands_dir=hands_dir, default_preset=default_preset, build_ink=True)
    segments = build_segments(prep["words"])
    hand = None
    if prep["hand_info"]:
        hi = prep["hand_info"]
        hand = Hand(
            hi["asset_path"],
            (float(hi["tip"][0]), float(hi["tip"][1])),
            float(hi["scale"]),
            float(hi["rotate"]),
            tint=str(hi.get("tint") or "none"),
        )

    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    pfx = f"{file_prefix}_" if file_prefix else ""
    contact_path = str(out_root / f"{pfx}contact_sheet.png")
    meta_path = str(out_root / f"{pfx}meta.json")
    outputs: Dict[str, Optional[str]] = {"contact_sheet": contact_path, "meta": meta_path}

    render_res = render_core(
        prep["words"],
        prep["ink"],
        segments,
        prep["duration"],
        prep["canvas"],
        prep["fps"],
        prep["style"],
        hand,
        prep["brush_radius"],
        {"contact_sheet": contact_path},
        None,
        sample_times=prep["sample_times"],
    )
    meta = _build_meta(prep, render_res, outputs)
    meta["contact_sheet"] = contact_path
    meta["meta_path"] = meta_path
    Path(meta_path).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def render_handwriting_spec(
    raw_spec: Dict[str, Any],
    *,
    output_dir: str,
    hands_dir: Optional[str] = None,
    default_preset: Optional[str] = None,
    file_prefix: str = "",
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Render full transparent overlay + optional preview MP4, frames, contact sheet, and meta.json."""
    if on_progress:
        on_progress(2, "preparing", "Validating handwriting spec and building glyph paths")
    prep = _prepare_spec(raw_spec, hands_dir=hands_dir, default_preset=default_preset, build_ink=True)
    segments = build_segments(prep["words"])
    hand = None
    if prep["hand_info"]:
        hi = prep["hand_info"]
        hand = Hand(
            hi["asset_path"],
            (float(hi["tip"][0]), float(hi["tip"][1])),
            float(hi["scale"]),
            float(hi["rotate"]),
            tint=str(hi.get("tint") or "none"),
        )

    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    pfx = f"{file_prefix}_" if file_prefix else ""

    ov_fmt = prep["overlay_format"]
    outputs: Dict[str, Optional[str]] = {
        "webm": str(out_root / (f"{file_prefix}.webm" if file_prefix else "overlay.webm")) if ov_fmt in ("webm", "both") else None,
        "mov": str(out_root / (f"{file_prefix}.mov" if file_prefix else "overlay.mov")) if ov_fmt in ("prores", "both") else None,
        "frames_dir": str(out_root / f"{pfx}frames") if prep["export_frames"] else None,
        "mp4": str(out_root / f"{pfx}preview.mp4") if prep["render_preview_mp4"] else None,
        "contact_sheet": str(out_root / f"{pfx}contact_sheet.png") if prep["render_contact_sheet"] else None,
        "meta": str(out_root / f"{pfx}meta.json"),
    }
    if not any(outputs[k] for k in ("webm", "mov", "frames_dir", "mp4", "contact_sheet")):
        raise HandwritingError("OUTPUT_NOT_REQUESTED", "At least one output target must be enabled")

    render_res = render_core(
        prep["words"],
        prep["ink"],
        segments,
        prep["duration"],
        prep["canvas"],
        prep["fps"],
        prep["style"],
        hand,
        prep["brush_radius"],
        outputs,
        prep["audio_path"],
        sample_times=prep["sample_times"],
        on_progress=on_progress,
    )

    if on_progress:
        on_progress(95, "verifying", "Verifying overlay alpha transparency")
    alpha_stats: Optional[Dict[str, Any]] = None
    sample_t = min(prep["duration"] * 0.85, max(0.0, float(prep["words"][-1].end or 0.0)))
    if outputs.get("mov"):
        alpha_stats = verify_overlay_alpha(outputs["mov"], sample_time=sample_t)
    if outputs.get("webm"):
        webm_alpha = verify_overlay_alpha(outputs["webm"], sample_time=sample_t)
        if alpha_stats is None:
            alpha_stats = webm_alpha
        else:
            alpha_stats["webm"] = webm_alpha

    meta = _build_meta(prep, render_res, outputs, alpha_stats=alpha_stats)
    Path(outputs["meta"]).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")  # type: ignore[arg-type]
    if on_progress:
        on_progress(100, "done", "Handwriting render complete")
    return meta


def make_job_id() -> str:
    return f"hw_{uuid.uuid4().hex[:12]}"


# ---------------------------------------------------------------- CLI compatibility
def _load_cli_spec(args) -> Tuple[str, Optional[List[Dict[str, Any]]], Optional[float], str]:
    text, explicit, duration, source = args.text, None, args.duration, args.timing_source
    if args.input:
        if not Path(args.input).is_file():
            raise HandwritingError("INVALID_HANDWRITING_SPEC", f"Input spec not found: {args.input}")
        spec = json.loads(Path(args.input).read_text(encoding="utf-8"))
        text = spec.get("text", text)
        explicit = spec.get("words", explicit)
        duration = spec.get("duration", duration)
        source = spec.get("timing_source", source)
    if args.timings:
        if not Path(args.timings).is_file():
            raise HandwritingError("TIMING_INVALID", f"Timings file not found: {args.timings}")
        data = json.loads(Path(args.timings).read_text(encoding="utf-8"))
        explicit = data["words"] if isinstance(data, dict) else data
        if isinstance(data, dict):
            duration = data.get("duration", duration)
            source = data.get("timing_source", source)
    if explicit is not None:
        explicit = normalize_explicit_timings(explicit)
        if text is None and explicit:
            text = " ".join(w["word"] for w in explicit)
        if source == "auto":
            source = "voice"
    if not text or not text.strip():
        raise HandwritingError("EMPTY_TEXT", "No text: pass --text, --input, or --timings with words")
    return text, explicit, duration, source


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--text")
    ap.add_argument("--input", help="JSON spec {text, words[{word,start,end}], duration}")
    ap.add_argument("--timings", help="JSON word timings from voice [{word,start,end}] or {words:[...]}")
    ap.add_argument("--timing-source", default="auto", choices=list(VALID_TIMING_SOURCES))
    ap.add_argument("--preset", default="taaraf", choices=sorted(PRESETS))
    ap.add_argument("--ink", help="#rrggbb override")
    ap.add_argument("--background", help="#rrggbb or 'transparent' (preview only; overlay is always transparent)")
    ap.add_argument("--canvas", default="1080x1920")
    ap.add_argument("--font-size", type=int, default=DEFAULT_FONT_SIZE)
    ap.add_argument("--margin", type=float, default=DEFAULT_MARGIN)
    ap.add_argument("--font", action="append", default=[])
    ap.add_argument("--hand", default="")
    ap.add_argument("--no-hand", action="store_true")
    ap.add_argument("--hand-tip", default="252,343")
    ap.add_argument("--hand-scale", type=float, default=DEFAULT_HAND_SCALE)
    ap.add_argument("--hand-rotate", type=float, default=DEFAULT_HAND_ROTATE)
    ap.add_argument("--hand-tint", "--pen-tint", dest="hand_tint", choices=list(VALID_HAND_TINTS), default=None)
    ap.add_argument("--fps", type=int, default=DEFAULT_FPS)
    ap.add_argument("--duration", type=float)
    ap.add_argument("--brush-radius", type=float, default=0.0)
    ap.add_argument("--auto-speed", type=float, default=DEFAULT_AUTO_SPEED)
    ap.add_argument("--audio", help="Voice file to mux into the preview MP4")
    ap.add_argument("--frames-dir", help="Transparent PNG sequence directory")
    ap.add_argument("--overlay-webm", help="Transparent VP9-alpha WebM")
    ap.add_argument("--overlay-mov", help="Transparent ProRes 4444 MOV")
    ap.add_argument("--out", help="Composited preview MP4")
    ap.add_argument("--contact-sheet")
    ap.add_argument("--meta", help="Write render metadata JSON")
    args = ap.parse_args(argv)

    try:
        outputs = {
            "frames_dir": args.frames_dir,
            "webm": args.overlay_webm,
            "mov": args.overlay_mov,
            "mp4": args.out,
            "contact_sheet": args.contact_sheet,
        }
        if not any(outputs.values()):
            raise HandwritingError(
                "OUTPUT_NOT_REQUESTED",
                "No output: pass --frames-dir, --overlay-webm, --overlay-mov, --out and/or --contact-sheet",
            )
        text, explicit, duration, source = _load_cli_spec(args)
        spec: Dict[str, Any] = {
            "text": text,
            "timing_source": source,
            "preset": args.preset,
            "canvas": args.canvas,
            "font_size": args.font_size,
            "margin": args.margin,
            "no_hand": args.no_hand,
            "hand_tip": args.hand_tip,
            "hand_scale": args.hand_scale,
            "hand_rotate": args.hand_rotate,
            "fps": args.fps,
            "brush_radius": args.brush_radius,
            "auto_speed": args.auto_speed,
        }
        if explicit is not None:
            spec["words"] = explicit
        if duration is not None:
            spec["duration"] = duration
        if args.ink:
            spec["ink"] = args.ink
        if args.background:
            spec["background"] = args.background
        if args.font:
            spec["fonts"] = args.font
        if args.hand:
            spec["hand"] = args.hand
        if args.hand_tint is not None:
            spec["hand_tint"] = args.hand_tint
        if args.audio:
            spec["audio"] = args.audio

        prep = _prepare_spec(spec, build_ink=True)
        segments = build_segments(prep["words"])
        hand = None
        if prep["hand_info"]:
            hi = prep["hand_info"]
            hand = Hand(
                hi["asset_path"],
                (float(hi["tip"][0]), float(hi["tip"][1])),
                float(hi["scale"]),
                float(hi["rotate"]),
                tint=str(hi.get("tint") or "none"),
            )
        res = render_core(
            prep["words"],
            prep["ink"],
            segments,
            prep["duration"],
            prep["canvas"],
            prep["fps"],
            prep["style"],
            hand,
            prep["brush_radius"],
            outputs,
            prep["audio_path"],
        )
        alpha_stats = None
        sample_t = min(prep["duration"] * 0.85, max(0.0, float(prep["words"][-1].end or 0.0)))
        if outputs.get("webm"):
            alpha_stats = verify_overlay_alpha(outputs["webm"], sample_time=sample_t)
        elif outputs.get("mov"):
            alpha_stats = verify_overlay_alpha(outputs["mov"], sample_time=sample_t)
        meta = _build_meta(prep, res, outputs, alpha_stats=alpha_stats)
        if args.meta:
            Path(args.meta).parent.mkdir(parents=True, exist_ok=True)
            Path(args.meta).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({k: meta[k] for k in ("text", "timing_source", "frames", "duration", "outputs")}, ensure_ascii=False))
        return 0
    except HandwritingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
