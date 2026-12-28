"""Multi-channel registry, credential directory layout, brand-leak markers, and scoped API keys.

Single source of truth for:
  - data/channels.json (0600) — channel profiles, language/RTL, creative brief, brand handles,
    per-channel platform On/Off switches, YouTube metadata defaults, and prompt prefixes.
  - data/channel_keys.json (0600) — SHA-256 hashed channel-scoped API keys (chk_<channel>_...).
  - credentials/channels/<channel_id>/ (0700) — isolated yt_token.json, yt_channel_info.json,
    meta_token.json, and optional per-channel google_client_secret.json.

CLI:
  python3 channels.py list
  python3 channels.py issue-key --channel <id> [--label <name>]
  python3 channels.py list-keys [--channel <id>]
  python3 channels.py revoke-key <key_id>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
CHANNELS_PATH = os.path.join(DATA_DIR, "channels.json")
CHANNEL_KEYS_PATH = os.path.join(DATA_DIR, "channel_keys.json")
CHANNEL_IDENTITIES_DIR = os.path.join(DATA_DIR, "channel_identities")
PROMPT_SETTINGS_PATH = os.path.join(DATA_DIR, "prompt_settings.json")
CREDS_DIR = os.environ.get("YOUTUBE_SCRIPT_DIR", os.path.join(BASE_DIR, "credentials"))
CHANNELS_CREDS_DIR = os.path.join(CREDS_DIR, "channels")

DEFAULT_CHANNEL_ID = "taaraf"
ALL_PLATFORMS: Tuple[str, ...] = ("youtube", "facebook", "instagram", "tiktok")
LONG_PLATFORMS: Tuple[str, ...] = ("youtube", "facebook")
RESERVED_CHANNEL_IDS = {"all", "default", "none", "new", "api", "settings", "keys"}
RTL_LANGUAGES = {"ar", "fa", "ur", "he"}

_CHANNEL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_LOCK = threading.RLock()

DEFAULT_TAARAF_THUMB_PREFIX = (
    "Vertical 9:16 vintage card illustration drawn in rich colored ink and watercolor on the exact same warm aged parchment paper (#EADBC0), "
    "ornate double-line border frame with subtle geometric corner ornaments and layered paper-cut 2.5D drop shadows. "
    "In the center, a symbolic, vivid colored editorial illustration representing:"
)
DEFAULT_TAARAF_POST_PREFIX = (
    "Vertical 9:16 editorial card illustration drawn in rich colored ink and watercolor on warm aged parchment paper (#EADBC0) "
    "with a classic double-line border frame and soft 2.5D paper-cut drop shadows. "
    "Both Arabic lines must be rendered in the exact same style without tashkeel (both lines without diacritics/vocalisation), "
    "with no empty decorative banners or ribbons. Depicting:"
)
DEFAULT_ENABLED_PLATFORMS: Dict[str, bool] = {
    "youtube": True,
    "facebook": False,
    "instagram": False,
    "tiktok": False,
}


class ChannelError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.extra = extra or {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _chmod_safe(path: str, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _write_json_0600(path: str, payload: Any) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    _chmod_safe(tmp, 0o600)
    os.replace(tmp, path)
    _chmod_safe(path, 0o600)


def _read_json(path: str, default: Any) -> Any:
    if not os.path.isfile(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def sanitize_channel_id(raw: Any) -> str:
    cid = str(raw or "").strip().lower()
    if not cid:
        raise ChannelError("CHANNEL_REQUIRED", "channel_id is required.", status_code=400)
    if cid in RESERVED_CHANNEL_IDS:
        raise ChannelError(
            "RESERVED_CHANNEL_ID",
            f"channel_id '{cid}' is reserved. Choose a different channel slug.",
            status_code=400,
        )
    if not _CHANNEL_ID_RE.match(cid):
        raise ChannelError(
            "INVALID_CHANNEL_ID",
            "channel_id must be 2-32 lowercase characters matching [a-z0-9][a-z0-9_-].",
            status_code=400,
        )
    return cid


def channel_creds_dir(channel_id: str, *, create: bool = False) -> str:
    cid = sanitize_channel_id(channel_id)
    d = os.path.join(CHANNELS_CREDS_DIR, cid)
    if create:
        os.makedirs(CHANNELS_CREDS_DIR, exist_ok=True)
        _chmod_safe(CHANNELS_CREDS_DIR, 0o700)
        os.makedirs(d, exist_ok=True)
        _chmod_safe(d, 0o700)
    return d


def _normalize_enabled_platforms(raw: Any, base: Optional[Dict[str, bool]] = None) -> Dict[str, bool]:
    out = dict(DEFAULT_ENABLED_PLATFORMS if base is None else base)
    if isinstance(raw, dict):
        for plat in ALL_PLATFORMS:
            if plat in raw:
                val = raw[plat]
                if isinstance(val, str):
                    out[plat] = val.strip().lower() not in ("0", "false", "no", "off", "")
                else:
                    out[plat] = bool(val)
    return {p: bool(out.get(p, False)) for p in ALL_PLATFORMS}


def _normalize_handles(raw: Any, base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    out = {p: "" for p in ALL_PLATFORMS}
    if isinstance(base, dict):
        for p in ALL_PLATFORMS:
            out[p] = str(base.get(p) or "").strip()
    if isinstance(raw, dict):
        for p in ALL_PLATFORMS:
            if p in raw and raw[p] is not None:
                out[p] = str(raw[p]).strip()
    return out


def _normalize_tags(raw: Any, fallback: Optional[List[str]] = None) -> List[str]:
    if raw is None:
        return list(fallback or [])
    if isinstance(raw, str):
        items = [t.strip().lstrip("#") for t in raw.split(",")]
    elif isinstance(raw, list):
        items = [str(t or "").strip().lstrip("#") for t in raw]
    else:
        return list(fallback or [])
    seen = set()
    out: List[str] = []
    for item in items:
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return out[:25]


def _normalize_youtube_defaults(
    raw: Any,
    base: Optional[Dict[str, Any]] = None,
    *,
    language: str = "ar",
    allow_rebind: bool = False,
) -> Dict[str, Any]:
    cur = dict(base or {})
    out = {
        "category_id": str(cur.get("category_id") or "27").strip() or "27",
        "privacy": str(cur.get("privacy") or "public").strip().lower() or "public",
        "default_tags": _normalize_tags(cur.get("default_tags"), []),
        "made_for_kids": bool(cur.get("made_for_kids", False)),
        "default_language": str(cur.get("default_language") or language or "ar").strip() or "ar",
        "expected_youtube_channel_id": str(cur.get("expected_youtube_channel_id") or "").strip(),
    }
    if isinstance(raw, dict):
        if "category_id" in raw and raw["category_id"] is not None:
            cat = str(raw["category_id"]).strip()
            if cat:
                out["category_id"] = cat
        if "privacy" in raw and raw["privacy"] is not None:
            priv = str(raw["privacy"]).strip().lower()
            if priv in ("public", "unlisted", "private"):
                out["privacy"] = priv
        if "default_tags" in raw:
            out["default_tags"] = _normalize_tags(raw.get("default_tags"), [])
        if "made_for_kids" in raw:
            val = raw["made_for_kids"]
            out["made_for_kids"] = (
                val.strip().lower() in ("1", "true", "yes", "on") if isinstance(val, str) else bool(val)
            )
        if "default_language" in raw and raw["default_language"] is not None:
            dl = str(raw["default_language"]).strip()
            if dl:
                out["default_language"] = dl
        if "expected_youtube_channel_id" in raw and (base is None or allow_rebind):
            out["expected_youtube_channel_id"] = str(raw.get("expected_youtube_channel_id") or "").strip()
    return out


def _normalize_prompts(raw: Any, base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    cur = dict(base or {})
    out = {
        "thumb_prompt_prefix": str(cur.get("thumb_prompt_prefix") or ""),
        "post_prompt_prefix": str(cur.get("post_prompt_prefix") or ""),
    }
    if isinstance(raw, dict):
        if "thumb_prompt_prefix" in raw and raw["thumb_prompt_prefix"] is not None:
            out["thumb_prompt_prefix"] = str(raw["thumb_prompt_prefix"]).strip()
        if "post_prompt_prefix" in raw and raw["post_prompt_prefix"] is not None:
            out["post_prompt_prefix"] = str(raw["post_prompt_prefix"]).strip()
    return out


def _default_taaraf_record() -> Dict[str, Any]:
    ps = _read_json(PROMPT_SETTINGS_PATH, {})
    if not isinstance(ps, dict):
        ps = {}
    thumb_prefix = str(ps.get("thumb_prompt_prefix") or DEFAULT_TAARAF_THUMB_PREFIX).strip()
    post_prefix = str(ps.get("post_prompt_prefix") or DEFAULT_TAARAF_POST_PREFIX).strip()
    now = _now_iso()
    return {
        "channel_id": DEFAULT_CHANNEL_ID,
        "display_name": "Taaraf",
        "short_label": "TAARAF",
        "accent_color": "#F59E0B",
        "language": "ar",
        "rtl": True,
        "topic_summary": "Egyptian & Arab history, geology, science, and untold true stories",
        "target_audience": "Curious Arabic-speaking viewers (Egypt & MENA)",
        "tone_guidelines": "Curious documentary storytelling with a crisp hook in the first 3 seconds",
        "bgm_style_rule": "Daf (frame drum) ONLY, ZERO musical instruments; wordless human vocals/humming allowed with NO lyrics.",
        "brand_theme": "taaraf-octopus",
        "brand_handle": "@taaraf.eg",
        "brand_subtext": "تعرف",
        "website_url": "https://taaraf.eg",
        "handles": {
            "youtube": "@taaraf_eg",
            "facebook": "https://www.facebook.com/taaraf.eg/",
            "instagram": "https://www.instagram.com/taaraf.eg/",
            "tiktok": "https://www.tiktok.com/@taaraf.eg",
        },
        "enabled_platforms": dict(DEFAULT_ENABLED_PLATFORMS),
        "youtube_defaults": {
            "category_id": "27",
            "privacy": "public",
            "default_tags": ["shorts", "facts", "taaraf"],
            "made_for_kids": False,
            "default_language": "ar",
            "expected_youtube_channel_id": "",
        },
        "prompts": {
            "thumb_prompt_prefix": thumb_prefix,
            "post_prompt_prefix": post_prefix,
        },
        "created_at": now,
        "updated_at": now,
    }


def _copy_if_missing_0600(src: str, dst: str) -> None:
    if not os.path.isfile(src) or os.path.isfile(dst):
        return
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        _chmod_safe(dst, 0o600)
    except OSError:
        pass


def ensure_channels_initialized() -> Dict[str, Any]:
    """Bootstrap data/channels.json with 'taaraf' and copy legacy creds non-destructively."""
    with _LOCK:
        store = _read_json(CHANNELS_PATH, None)
        if not isinstance(store, dict) or not isinstance(store.get("channels"), dict):
            store = {
                "default_channel_id": DEFAULT_CHANNEL_ID,
                "channels": {DEFAULT_CHANNEL_ID: _default_taaraf_record()},
            }
            _write_json_0600(CHANNELS_PATH, store)
        elif DEFAULT_CHANNEL_ID not in store["channels"]:
            store["channels"][DEFAULT_CHANNEL_ID] = _default_taaraf_record()
            store.setdefault("default_channel_id", DEFAULT_CHANNEL_ID)
            _write_json_0600(CHANNELS_PATH, store)

        # Ensure taaraf credentials directory and migrate legacy files non-destructively.
        t_dir = channel_creds_dir(DEFAULT_CHANNEL_ID, create=True)
        _copy_if_missing_0600(os.path.join(CREDS_DIR, "yt_token.json"), os.path.join(t_dir, "yt_token.json"))
        _copy_if_missing_0600(os.path.join(CREDS_DIR, "meta_token.json"), os.path.join(t_dir, "meta_token.json"))
        return store


def _normalize_channel_view(cid: str, raw: Dict[str, Any]) -> Dict[str, Any]:
    lang = str(raw.get("language") or "ar").strip().lower() or "ar"
    rtl_raw = raw.get("rtl")
    rtl = (lang.split("-")[0] in RTL_LANGUAGES) if rtl_raw is None else bool(rtl_raw)
    accent = str(raw.get("accent_color") or "#F59E0B").strip()
    if not _HEX_COLOR_RE.match(accent):
        accent = "#F59E0B"
    disp = str(raw.get("display_name") or cid).strip() or cid
    short_label = str(raw.get("short_label") or disp[:10].upper()).strip()[:16] or cid.upper()[:10]
    return {
        "channel_id": cid,
        "display_name": disp,
        "short_label": short_label,
        "accent_color": accent,
        "language": lang,
        "rtl": rtl,
        "topic_summary": str(raw.get("topic_summary") or "").strip(),
        "target_audience": str(raw.get("target_audience") or "").strip(),
        "tone_guidelines": str(raw.get("tone_guidelines") or "").strip(),
        "bgm_style_rule": str(raw.get("bgm_style_rule") or "").strip(),
        "brand_theme": str(raw.get("brand_theme") or "").strip(),
        "brand_handle": str(raw.get("brand_handle") or "").strip(),
        "brand_subtext": str(raw.get("brand_subtext") or "").strip(),
        "website_url": str(raw.get("website_url") or "").strip(),
        "handles": _normalize_handles(raw.get("handles")),
        "enabled_platforms": _normalize_enabled_platforms(raw.get("enabled_platforms")),
        "youtube_defaults": _normalize_youtube_defaults(raw.get("youtube_defaults"), language=lang),
        "prompts": _normalize_prompts(raw.get("prompts")),
        "created_at": str(raw.get("created_at") or ""),
        "updated_at": str(raw.get("updated_at") or ""),
    }


def list_channels() -> List[Dict[str, Any]]:
    store = ensure_channels_initialized()
    out: List[Dict[str, Any]] = []
    for cid, raw in store.get("channels", {}).items():
        if isinstance(raw, dict):
            out.append(_normalize_channel_view(cid, raw))
    out.sort(key=lambda c: (0 if c["channel_id"] == DEFAULT_CHANNEL_ID else 1, c["channel_id"]))
    return out


def channel_exists(channel_id: str) -> bool:
    try:
        cid = sanitize_channel_id(channel_id)
    except ChannelError:
        return False
    store = ensure_channels_initialized()
    return cid in store.get("channels", {})


def get_channel(channel_id: str) -> Dict[str, Any]:
    cid = sanitize_channel_id(channel_id)
    store = ensure_channels_initialized()
    raw = store.get("channels", {}).get(cid)
    if not isinstance(raw, dict):
        raise ChannelError("CHANNEL_NOT_FOUND", f"Channel '{cid}' not found.", status_code=404)
    return _normalize_channel_view(cid, raw)


def get_channel_or_default(channel_id: Optional[str]) -> Dict[str, Any]:
    raw_cid = str(channel_id or "").strip() or DEFAULT_CHANNEL_ID
    return get_channel(raw_cid)


def create_channel(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ChannelError("INVALID_PAYLOAD", "JSON object required.", status_code=400)
    cid = sanitize_channel_id(payload.get("channel_id"))
    disp = str(payload.get("display_name") or "").strip()
    if not disp:
        raise ChannelError("DISPLAY_NAME_REQUIRED", "display_name is required.", status_code=400)
    lang = str(payload.get("language") or "en").strip().lower() or "en"
    rtl_val = payload.get("rtl")
    rtl = (lang.split("-")[0] in RTL_LANGUAGES) if rtl_val is None else bool(rtl_val)
    accent = str(payload.get("accent_color") or "#38BDF8").strip()
    if not _HEX_COLOR_RE.match(accent):
        accent = "#38BDF8"
    now = _now_iso()
    record = {
        "channel_id": cid,
        "display_name": disp[:80],
        "short_label": str(payload.get("short_label") or disp[:10].upper()).strip()[:16] or cid.upper()[:10],
        "accent_color": accent,
        "language": lang,
        "rtl": rtl,
        "topic_summary": str(payload.get("topic_summary") or "").strip()[:500],
        "target_audience": str(payload.get("target_audience") or "").strip()[:500],
        "tone_guidelines": str(payload.get("tone_guidelines") or "").strip()[:1000],
        "bgm_style_rule": str(payload.get("bgm_style_rule") or "").strip()[:1000],
        "brand_theme": str(payload.get("brand_theme") or "").strip()[:80],
        "brand_handle": str(payload.get("brand_handle") or "").strip()[:120],
        "brand_subtext": str(payload.get("brand_subtext") or "").strip()[:80],
        "website_url": str(payload.get("website_url") or "").strip()[:240],
        "handles": _normalize_handles(payload.get("handles")),
        "enabled_platforms": _normalize_enabled_platforms(payload.get("enabled_platforms")),
        "youtube_defaults": _normalize_youtube_defaults(payload.get("youtube_defaults"), language=lang),
        # Never inherit Taaraf's parchment prompt prefixes into new channels.
        "prompts": _normalize_prompts(payload.get("prompts"), {"thumb_prompt_prefix": "", "post_prompt_prefix": ""}),
        "created_at": now,
        "updated_at": now,
    }
    with _LOCK:
        store = ensure_channels_initialized()
        if cid in store["channels"]:
            raise ChannelError("CHANNEL_EXISTS", f"Channel '{cid}' already exists.", status_code=409)
        store["channels"][cid] = record
        _write_json_0600(CHANNELS_PATH, store)
    channel_creds_dir(cid, create=True)
    return _normalize_channel_view(cid, record)


def update_channel(channel_id: str, payload: Dict[str, Any], *, allow_rebind_youtube: bool = False) -> Dict[str, Any]:
    cid = sanitize_channel_id(channel_id)
    if not isinstance(payload, dict):
        raise ChannelError("INVALID_PAYLOAD", "JSON object required.", status_code=400)
    with _LOCK:
        store = ensure_channels_initialized()
        raw = store.get("channels", {}).get(cid)
        if not isinstance(raw, dict):
            raise ChannelError("CHANNEL_NOT_FOUND", f"Channel '{cid}' not found.", status_code=404)
        cur = _normalize_channel_view(cid, raw)

        for str_key, max_len in (
            ("display_name", 80),
            ("short_label", 16),
            ("topic_summary", 500),
            ("target_audience", 500),
            ("tone_guidelines", 1000),
            ("bgm_style_rule", 1000),
            ("brand_theme", 80),
            ("brand_handle", 120),
            ("brand_subtext", 80),
            ("website_url", 240),
        ):
            if str_key in payload and payload[str_key] is not None:
                val = str(payload[str_key]).strip()[:max_len]
                if str_key == "display_name" and not val:
                    raise ChannelError("DISPLAY_NAME_REQUIRED", "display_name cannot be empty.", status_code=400)
                cur[str_key] = val

        if "accent_color" in payload and payload["accent_color"] is not None:
            ac = str(payload["accent_color"]).strip()
            if not _HEX_COLOR_RE.match(ac):
                raise ChannelError("INVALID_ACCENT_COLOR", "accent_color must be a hex color like #F59E0B.", status_code=400)
            cur["accent_color"] = ac

        if "language" in payload and payload["language"] is not None:
            lang = str(payload["language"]).strip().lower()
            if lang:
                cur["language"] = lang
                if "rtl" not in payload:
                    cur["rtl"] = lang.split("-")[0] in RTL_LANGUAGES
        if "rtl" in payload and payload["rtl"] is not None:
            rv = payload["rtl"]
            cur["rtl"] = rv.strip().lower() in ("1", "true", "yes", "on") if isinstance(rv, str) else bool(rv)

        if "handles" in payload:
            cur["handles"] = _normalize_handles(payload.get("handles"), cur["handles"])
        if "enabled_platforms" in payload:
            cur["enabled_platforms"] = _normalize_enabled_platforms(
                payload.get("enabled_platforms"), cur["enabled_platforms"]
            )
        if "youtube_defaults" in payload:
            cur["youtube_defaults"] = _normalize_youtube_defaults(
                payload.get("youtube_defaults"),
                cur["youtube_defaults"],
                language=cur["language"],
                allow_rebind=allow_rebind_youtube,
            )
        if "prompts" in payload:
            cur["prompts"] = _normalize_prompts(payload.get("prompts"), cur["prompts"])

        cur["updated_at"] = _now_iso()
        store["channels"][cid] = cur
        _write_json_0600(CHANNELS_PATH, store)

    if cid == DEFAULT_CHANNEL_ID and "prompts" in payload:
        _write_json_0600(PROMPT_SETTINGS_PATH, cur["prompts"])
    return _normalize_channel_view(cid, cur)


def delete_channel(channel_id: str, reels_dir: Optional[str] = None) -> Dict[str, Any]:
    cid = sanitize_channel_id(channel_id)
    if cid == DEFAULT_CHANNEL_ID:
        raise ChannelError(
            "CANNOT_DELETE_DEFAULT_CHANNEL",
            f"Default channel '{DEFAULT_CHANNEL_ID}' cannot be deleted.",
            status_code=400,
        )
    rroot = reels_dir or os.path.join(DATA_DIR, "reels")
    if os.path.isdir(rroot):
        owned: List[str] = []
        for entry in sorted(os.listdir(rroot)):
            mpath = os.path.join(rroot, entry, "metadata.json")
            if not os.path.isfile(mpath):
                continue
            try:
                m = json.load(open(mpath, "r", encoding="utf-8"))
                mcid = str(m.get("channel_id") or DEFAULT_CHANNEL_ID).strip().lower() or DEFAULT_CHANNEL_ID
                if mcid == cid:
                    owned.append(entry)
            except Exception:
                continue
        if owned:
            raise ChannelError(
                "CHANNEL_HAS_REELS",
                f"Cannot delete channel '{cid}' because {len(owned)} reel(s) belong to it.",
                status_code=409,
                extra={"reels": owned[:20], "count": len(owned)},
            )
    with _LOCK:
        store = ensure_channels_initialized()
        if cid not in store.get("channels", {}):
            raise ChannelError("CHANNEL_NOT_FOUND", f"Channel '{cid}' not found.", status_code=404)
        del store["channels"][cid]
        _write_json_0600(CHANNELS_PATH, store)
    return {"deleted": cid}


def is_platform_enabled(channel_id: str, platform: str) -> bool:
    plat = str(platform or "").strip().lower()
    if plat not in ALL_PLATFORMS:
        return False
    ch = get_channel(channel_id)
    return bool((ch.get("enabled_platforms") or {}).get(plat, False))


def get_enabled_platforms(channel_id: str, fmt: str = "reel") -> List[str]:
    ch = get_channel(channel_id)
    ep = ch.get("enabled_platforms") or {}
    allowed = LONG_PLATFORMS if str(fmt or "reel").strip().lower() == "long" else ALL_PLATFORMS
    return [p for p in allowed if bool(ep.get(p, False))]


def assert_youtube_channel_unique(channel_id: str, yt_uc_id: str) -> None:
    """Reject binding the same YouTube UC... channel ID to two different Studio channels."""
    cid = sanitize_channel_id(channel_id)
    uc = str(yt_uc_id or "").strip()
    if not uc:
        raise ChannelError("YOUTUBE_CHANNEL_ID_MISSING", "YouTube API did not return a channel ID.", status_code=400)
    store = ensure_channels_initialized()
    for other_cid, raw in store.get("channels", {}).items():
        if other_cid == cid or not isinstance(raw, dict):
            continue
        other_uc = str(((raw.get("youtube_defaults") or {}).get("expected_youtube_channel_id")) or "").strip()
        if other_uc and other_uc == uc:
            raise ChannelError(
                "DUPLICATE_YOUTUBE_CHANNEL",
                f"YouTube channel '{uc}' is already bound to Studio channel '{other_cid}'. "
                "Select a different Brand Account on Google's consent screen.",
                status_code=409,
                extra={"bound_channel_id": other_cid, "youtube_channel_id": uc},
            )


def lock_youtube_channel_id(
    channel_id: str,
    yt_uc_id: str,
    yt_info: Optional[Dict[str, Any]] = None,
    *,
    allow_rebind: bool = False,
) -> Dict[str, Any]:
    cid = sanitize_channel_id(channel_id)
    uc = str(yt_uc_id or "").strip()
    assert_youtube_channel_unique(cid, uc)
    with _LOCK:
        store = ensure_channels_initialized()
        raw = store.get("channels", {}).get(cid)
        if not isinstance(raw, dict):
            raise ChannelError("CHANNEL_NOT_FOUND", f"Channel '{cid}' not found.", status_code=404)
        yd = dict(raw.get("youtube_defaults") or {})
        existing_uc = str(yd.get("expected_youtube_channel_id") or "").strip()
        if existing_uc and existing_uc != uc and not allow_rebind:
            raise ChannelError(
                "YOUTUBE_CHANNEL_MISMATCH",
                f"Studio channel '{cid}' is locked to YouTube channel '{existing_uc}', "
                f"but OAuth returned '{uc}'. Pass allow_rebind=true to intentionally rebind.",
                status_code=409,
                extra={"expected": existing_uc, "actual": uc},
            )
        yd["expected_youtube_channel_id"] = uc
        raw["youtube_defaults"] = yd
        raw["updated_at"] = _now_iso()
        store["channels"][cid] = raw
        _write_json_0600(CHANNELS_PATH, store)

    if isinstance(yt_info, dict):
        info_path = os.path.join(channel_creds_dir(cid, create=True), "yt_channel_info.json")
        payload = dict(yt_info)
        payload["id"] = uc
        payload["channel_id"] = cid
        payload["verified_at"] = _now_iso()
        _write_json_0600(info_path, payload)
    return _normalize_channel_view(cid, raw)


def _extract_handle_markers(value: str) -> List[str]:
    v = str(value or "").strip()
    if not v:
        return []
    out: List[str] = []
    if v.startswith("http://") or v.startswith("https://"):
        parsed = urllib.parse.urlsplit(v)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        path_parts = [p for p in (parsed.path or "").split("/") if p]
        social_hosts = ("facebook.com", "fb.com", "instagram.com", "tiktok.com", "youtube.com", "youtu.be", "x.com", "twitter.com")
        if host and host not in social_hosts and not any(host.endswith("." + sh) for sh in social_hosts):
            out.append(host)
        for seg in path_parts:
            seg_low = seg.lower().strip()
            if seg_low in ("reels", "reel", "videos", "video", "channel", "c", "user", "shorts"):
                continue
            if len(seg_low) >= 4:
                out.append(seg_low)
                if not seg_low.startswith("@") and "." in seg_low:
                    out.append("@" + seg_low)
    else:
        vl = v.lower().strip()
        if len(vl) >= 4:
            out.append(vl)
            if vl.startswith("@"):
                bare = vl[1:].strip()
                if len(bare) >= 4:
                    out.append(bare)
    return out


def _extract_channel_identity_markers(ch: Dict[str, Any]) -> List[str]:
    """Return all distinctive identity markers (handles w/ & w/o @, id, display_name, subtext, series title)."""
    out: List[str] = []
    raw_sources = [ch.get("brand_handle", ""), ch.get("website_url", "")] + list((ch.get("handles") or {}).values())
    for src in raw_sources:
        out.extend(_extract_handle_markers(src))
    for field in ("channel_id", "display_name", "brand_subtext"):
        val = str(ch.get(field) or "").strip().lower()
        if len(val) >= 4:
            out.append(val)
    topic = str(ch.get("topic_summary") or "").strip()
    if ":" in topic:
        prefix = topic.split(":", 1)[0].strip().lower()
        words = prefix.split()
        if 8 <= len(prefix) <= 60 and 2 <= len(words) <= 6:
            out.append(prefix)
    return out


def get_other_channels_brand_markers(channel_id: str) -> List[Dict[str, str]]:
    """Return distinctive handles, domains, names, and series titles belonging to OTHER registered channels."""
    try:
        cid = sanitize_channel_id(channel_id)
    except ChannelError:
        cid = DEFAULT_CHANNEL_ID
    own = set()
    try:
        own_ch = get_channel(cid)
        for m in _extract_channel_identity_markers(own_ch):
            own.add(m)
    except ChannelError:
        pass

    markers: List[Dict[str, str]] = []
    seen = set()
    for ch in list_channels():
        if ch["channel_id"] == cid:
            continue
        for m in _extract_channel_identity_markers(ch):
            if len(m) < 4 or m in own or (ch["channel_id"], m) in seen:
                continue
            seen.add((ch["channel_id"], m))
            markers.append({"owner_channel_id": ch["channel_id"], "marker": m})
    return markers


# ------------------------------------------------------------------ Scoped Channel API Keys


def _read_channel_keys() -> List[Dict[str, Any]]:
    data = _read_json(CHANNEL_KEYS_PATH, [])
    return list(data) if isinstance(data, list) else []


def _write_channel_keys(keys: List[Dict[str, Any]]) -> None:
    _write_json_0600(CHANNEL_KEYS_PATH, keys)


def issue_channel_key(channel_id: str, label: str = "") -> Dict[str, Any]:
    cid = sanitize_channel_id(channel_id)
    # Confirm channel exists before issuing a key.
    get_channel(cid)
    raw_key = f"chk_{cid}_{secrets.token_urlsafe(24)}"
    key_id = f"ck_{secrets.token_hex(6)}"
    rec = {
        "key_id": key_id,
        "channel_id": cid,
        "label": str(label or f"{cid}-agent").strip()[:64],
        "key_prefix": raw_key[: min(len(raw_key), len(f"chk_{cid}_") + 6)] + "…",
        "key_hash": _sha256_text(raw_key),
        "created_at": _now_iso(),
        "revoked": False,
    }
    with _LOCK:
        keys = _read_channel_keys()
        keys.append(rec)
        _write_channel_keys(keys)
    return {
        "key_id": key_id,
        "channel_id": cid,
        "label": rec["label"],
        "key_prefix": rec["key_prefix"],
        "api_key": raw_key,  # shown once only
        "created_at": rec["created_at"],
    }


def list_channel_keys(channel_id: Optional[str] = None) -> List[Dict[str, Any]]:
    filter_cid = sanitize_channel_id(channel_id) if channel_id else None
    with _LOCK:
        keys = _read_channel_keys()
    return [
        {k: v for k, v in item.items() if k != "key_hash"}
        for item in keys
        if not filter_cid or item.get("channel_id") == filter_cid
    ]


def revoke_channel_key(key_id: str, channel_id: Optional[str] = None) -> bool:
    filter_cid = sanitize_channel_id(channel_id) if channel_id else None
    with _LOCK:
        keys = _read_channel_keys()
        for item in keys:
            if item.get("key_id") == key_id and (not filter_cid or item.get("channel_id") == filter_cid):
                item["revoked"] = True
                item["revoked_at"] = _now_iso()
                _write_channel_keys(keys)
                return True
    return False


def resolve_channel_from_key(bearer_token: str) -> Optional[str]:
    tok = str(bearer_token or "").strip()
    if not tok or not tok.startswith("chk_"):
        return None
    tok_hash = _sha256_text(tok)
    with _LOCK:
        keys = _read_channel_keys()
    for item in keys:
        if not item.get("revoked") and secrets.compare_digest(str(item.get("key_hash") or ""), tok_hash):
            return str(item.get("channel_id") or "")
    return None


# ------------------------------------------------------------------ CLI


def _cli() -> None:
    ap = argparse.ArgumentParser(description="Manage multi-channel profiles and channel-scoped API keys.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="List configured channels")

    p_issue = sub.add_parser("issue-key", help="Issue a new channel-scoped API key (shown once)")
    p_issue.add_argument("--channel", required=True, help="Channel slug/id")
    p_issue.add_argument("--label", default="", help="Optional human label")

    p_lkeys = sub.add_parser("list-keys", help="List issued channel-scoped API keys")
    p_lkeys.add_argument("--channel", default="", help="Optional channel filter")

    p_rev = sub.add_parser("revoke-key", help="Revoke a channel-scoped API key by key_id")
    p_rev.add_argument("key_id", help="Key ID (ck_...)")

    args = ap.parse_args()
    if args.cmd == "list":
        for ch in list_channels():
            on_plats = [p for p, on in ch["enabled_platforms"].items() if on]
            yt_uc = ch["youtube_defaults"].get("expected_youtube_channel_id") or "(unlocked)"
            print(f"{ch['channel_id']:<16} lang={ch['language']:<4} on={','.join(on_plats) or 'none':<20} yt_id={yt_uc}  name={ch['display_name']}")
    elif args.cmd == "issue-key":
        res = issue_channel_key(args.channel, label=args.label)
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.cmd == "list-keys":
        rows = list_channel_keys(args.channel or None)
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    elif args.cmd == "revoke-key":
        ok = revoke_channel_key(args.key_id)
        if not ok:
            raise SystemExit(f"Key not found: {args.key_id}")
        print(f"Revoked {args.key_id}")


_HEX6_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_BCP47_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_REQUIRED_PALETTE_ROLES = ("paper", "ink", "accent", "highlight")
_REQUIRED_TYPO_ROLES = ("headline", "subhead", "caption")
_VALID_CAPTION_POSITIONS = ("bottom", "top", "center")
_VALID_PUBLISHING_MODES = ("auto", "manual")


def _identity_path(channel_id: str) -> str:
    cid = sanitize_channel_id(channel_id)
    return os.path.join(CHANNEL_IDENTITIES_DIR, f"{cid}.json")


def _id_err(field: str, msg: str) -> ChannelError:
    return ChannelError(
        "INVALID_IDENTITY",
        f"Invalid identity field '{field}': {msg}",
        status_code=422,
        extra={"field": field},
    )


def _require_hex6(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _HEX6_RE.match(value.strip()):
        raise _id_err(field, f"must be a 6-digit hex color matching ^#[0-9A-Fa-f]{{6}}$ (got {value!r}).")
    return value.strip().upper()


def _require_nonempty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _id_err(field, "must be a non-empty string.")
    return value.strip()


def validate_channel_identity(payload: Any, channel_id: str) -> Dict[str, Any]:
    """Validate a per-channel identity document (ci_0c3ab07db27a schema).

    Preserves extra additive keys while enforcing all required fields, strict
    6-digit hex colors, valid caption position, placeholders, timezone, and
    publishing mode. Server-owned fields (channel_id, version, updated_at) are
    stripped here and assigned by put_channel_identity().
    """
    if not isinstance(payload, dict):
        raise _id_err("body", "must be a JSON object.")
    doc = dict(payload)

    # palette
    palette = doc.get("palette")
    if not isinstance(palette, dict):
        raise _id_err("palette", "must be an object of hex color strings.")
    clean_palette: Dict[str, str] = {}
    for role in _REQUIRED_PALETTE_ROLES:
        if role not in palette:
            raise _id_err(f"palette.{role}", "is required.")
    for role, val in palette.items():
        rkey = _require_nonempty_str(role, "palette")
        clean_palette[rkey] = _require_hex6(val, f"palette.{rkey}")
    doc["palette"] = clean_palette

    # typography
    typo = doc.get("typography")
    if not isinstance(typo, dict):
        raise _id_err("typography", "must be an object with headline, subhead, and caption.")
    clean_typo: Dict[str, Any] = dict(typo)
    for role in _REQUIRED_TYPO_ROLES:
        if role not in typo:
            raise _id_err(f"typography.{role}", "is required.")
        entry = typo[role]
        if not isinstance(entry, dict):
            raise _id_err(f"typography.{role}", "must be an object with family and size_px.")
        family = _require_nonempty_str(entry.get("family"), f"typography.{role}.family")
        size_px = entry.get("size_px")
        if size_px is not None:
            if isinstance(size_px, bool) or not isinstance(size_px, (int, float)) or size_px <= 0:
                raise _id_err(f"typography.{role}.size_px", "must be a positive number or null.")
        clean_entry = dict(entry)
        clean_entry["family"] = family
        clean_entry["size_px"] = size_px
        clean_typo[role] = clean_entry
    doc["typography"] = clean_typo

    # layer_order
    layer_order = doc.get("layer_order")
    if not isinstance(layer_order, list) or not layer_order:
        raise _id_err("layer_order", "must be a non-empty array of strings.")
    doc["layer_order"] = [
        _require_nonempty_str(item, f"layer_order[{i}]")
        for i, item in enumerate(layer_order)
    ]

    # caption
    caption = doc.get("caption")
    if not isinstance(caption, dict):
        raise _id_err("caption", "must be an object with size_px, highlight_color, and position.")
    cap_size = caption.get("size_px")
    if isinstance(cap_size, bool) or not isinstance(cap_size, int) or cap_size <= 0:
        raise _id_err("caption.size_px", "must be a positive integer.")
    cap_hl = _require_hex6(caption.get("highlight_color"), "caption.highlight_color")
    cap_pos = caption.get("position")
    if not isinstance(cap_pos, str) or cap_pos.strip().lower() not in _VALID_CAPTION_POSITIONS:
        raise _id_err("caption.position", f"must be one of {list(_VALID_CAPTION_POSITIONS)}.")
    clean_cap = dict(caption)
    clean_cap["size_px"] = cap_size
    clean_cap["highlight_color"] = cap_hl
    clean_cap["position"] = cap_pos.strip().lower()
    if "text_color" in caption and caption["text_color"] is not None:
        clean_cap["text_color"] = _require_hex6(caption["text_color"], "caption.text_color")
    for k, v in list(caption.items()):
        if k.endswith("_color") and k not in ("highlight_color", "text_color") and v is not None:
            clean_cap[k] = _require_hex6(v, f"caption.{k}")
    doc["caption"] = clean_cap

    # thread
    thread = doc.get("thread")
    if not isinstance(thread, dict):
        raise _id_err("thread", "must be an object with color, from, to, and angle_deg.")
    clean_thread = dict(thread)
    clean_thread["color"] = _require_hex6(thread.get("color"), "thread.color")
    clean_thread["from"] = _require_nonempty_str(thread.get("from"), "thread.from")
    clean_thread["to"] = _require_nonempty_str(thread.get("to"), "thread.to")
    angle = thread.get("angle_deg")
    if isinstance(angle, bool) or not isinstance(angle, (int, float)):
        raise _id_err("thread.angle_deg", "must be a number.")
    clean_thread["angle_deg"] = angle
    doc["thread"] = clean_thread

    # background_prompt
    bg_prompt = _require_nonempty_str(doc.get("background_prompt"), "background_prompt")
    if "{headline}" not in bg_prompt or "{subhead}" not in bg_prompt:
        raise _id_err("background_prompt", "must contain '{headline}' and '{subhead}' placeholders.")
    doc["background_prompt"] = bg_prompt

    # voice
    voice = doc.get("voice")
    if not isinstance(voice, dict):
        raise _id_err("voice", "must be an object with name and pace_wps.")
    clean_voice = dict(voice)
    clean_voice["name"] = _require_nonempty_str(voice.get("name"), "voice.name")
    pace = voice.get("pace_wps")
    if pace is not None:
        if isinstance(pace, bool) or not isinstance(pace, (int, float)) or pace <= 0:
            raise _id_err("voice.pace_wps", "must be a positive number or null.")
    clean_voice["pace_wps"] = pace
    doc["voice"] = clean_voice

    # language
    lang = _require_nonempty_str(doc.get("language"), "language")
    if not _BCP47_RE.match(lang):
        raise _id_err("language", f"must be a valid BCP-47 language tag (got {lang!r}).")
    doc["language"] = lang

    # cadence
    cadence = doc.get("cadence")
    if not isinstance(cadence, dict):
        raise _id_err("cadence", "must be an object with days, time, and timezone.")
    days = cadence.get("days")
    if not isinstance(days, list) or not days:
        raise _id_err("cadence.days", "must be a non-empty array of strings.")
    clean_days = [_require_nonempty_str(d, f"cadence.days[{i}]") for i, d in enumerate(days)]
    ctime = _require_nonempty_str(cadence.get("time"), "cadence.time")
    if not _HHMM_RE.match(ctime):
        raise _id_err("cadence.time", f"must match HH:MM (got {ctime!r}).")
    tz_name = _require_nonempty_str(cadence.get("timezone"), "cadence.timezone")
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(tz_name)
    except Exception:
        raise _id_err("cadence.timezone", f"unknown IANA timezone '{tz_name}'.")
    clean_cad = dict(cadence)
    clean_cad["days"] = clean_days
    clean_cad["time"] = ctime
    clean_cad["timezone"] = tz_name
    doc["cadence"] = clean_cad

    # publishing
    pub = doc.get("publishing")
    if not isinstance(pub, str) or pub.strip().lower() not in _VALID_PUBLISHING_MODES:
        raise _id_err("publishing", f"must be one of {list(_VALID_PUBLISHING_MODES)}.")
    doc["publishing"] = pub.strip().lower()

    # Strip server-owned fields; put_channel_identity() assigns them.
    doc["channel_id"] = channel_id
    doc.pop("version", None)
    doc.pop("updated_at", None)
    return doc


def has_channel_identity(channel_id: str) -> bool:
    try:
        return os.path.isfile(_identity_path(channel_id))
    except ChannelError:
        return False


def get_channel_identity(channel_id: str) -> Dict[str, Any]:
    cid = sanitize_channel_id(channel_id)
    if not channel_exists(cid):
        raise ChannelError("CHANNEL_NOT_FOUND", f"Channel '{cid}' not found.", status_code=404)
    path = _identity_path(cid)
    if not os.path.isfile(path):
        raise ChannelError(
            "IDENTITY_NOT_FOUND",
            f"No identity document registered for channel '{cid}'.",
            status_code=404,
        )
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except Exception as exc:
        raise ChannelError(
            "IDENTITY_CORRUPT",
            f"Identity document for channel '{cid}' could not be read: {exc}",
            status_code=500,
        ) from exc
    if not isinstance(doc, dict):
        raise ChannelError(
            "IDENTITY_CORRUPT",
            f"Identity document for channel '{cid}' is not a JSON object.",
            status_code=500,
        )
    return doc


def put_channel_identity(channel_id: str, payload: Any) -> Dict[str, Any]:
    cid = sanitize_channel_id(channel_id)
    if not channel_exists(cid):
        raise ChannelError("CHANNEL_NOT_FOUND", f"Channel '{cid}' not found.", status_code=404)
    clean_doc = validate_channel_identity(payload, cid)
    with _LOCK:
        os.makedirs(CHANNEL_IDENTITIES_DIR, exist_ok=True)
        _chmod_safe(CHANNEL_IDENTITIES_DIR, 0o700)
        path = _identity_path(cid)
        prev_version = 0
        if os.path.isfile(path):
            prev = _read_json(path, {})
            if isinstance(prev, dict) and isinstance(prev.get("version"), int) and prev["version"] > 0:
                prev_version = prev["version"]
        clean_doc["channel_id"] = cid
        clean_doc["version"] = prev_version + 1
        clean_doc["updated_at"] = _now_iso()
        _write_json_0600(path, clean_doc)
    return clean_doc


if __name__ == "__main__":
    _cli()
