"""Capabilities, template catalogs, cover templates, and system manifest for Reels Studio."""

from __future__ import annotations

import os
from typing import Any, Dict, List

from fastapi import APIRouter

import artcraft_renderer
import bgm_catalog
import chrome_overlay_renderer
import flow_media
import gpu_preprocess
import overlay_renderer
import overlay_templates
import snippet_catalog

try:
    _EC_INFO = overlay_renderer.get_effectcraft_info()
    _EC_CATEGORIES = overlay_renderer.get_effect_categories()
except Exception:
    _EC_INFO = {
        "version": overlay_renderer.PINNED_EFFECTCRAFT_VERSION,
        "pinned_version": overlay_renderer.PINNED_EFFECTCRAFT_VERSION,
        "effects_count": 308,
        "commands_count": 766,
        "changelog": overlay_renderer.EFFECTCRAFT_VERSION_CHANGELOG,
    }
    _EC_CATEGORIES = []

router = APIRouter()
MAX_IMAGE_UPLOAD_MB = max(1, int(os.environ.get("REELS_MAX_IMAGE_UPLOAD_MB", "10") or "10"))

TEMPLATES_CATALOG = [
    {
        "id": "flow-images",
        "name": "Flow-Images (Generated Images + Transparent Skia + Pop Captions)",
        "desc": "Strict Profile 1: Generate any # of scene images via Google Flow with prompts tailored to leave clean negative space in the exact Skia placement zone, layer transparent Skia snippets on top in that exact placement, and burn Pop Captions (lalezar ONLY) highlighting spoken words.",
        "tools": "Google Flow Images (CDP 9223) + ffmpeg Ken Burns + Transparent Skia Snippets + Pop Captions (lalezar)",
        "visual_source": "google_flow_images_and_transparent_skia",
        "ken_burns": True,
        "allowed_fonts": ["lalezar"],
        "allowed_caption_styles": ["lalezar_pop", "none"],
        "skia_transparent_required": True,
        "visual_identity": flow_media.UNIFIED_VISUAL_IDENTITY,
        "placement_zones": {
            "9:16": {
                "top": "Upper third (y: 150..720) — prompt must keep upper sky/space clean & uncluttered for transparent Skia",
                "center": "Middle band (y: 560..1360) — prompt must frame subject at edges/background with clean center",
                "bottom": "Lower-mid band (y: 1020..1540, above captions) — prompt must keep lower-mid clean",
                "fullscreen": "Full frame with dark atmospheric scrim/negative space; keep y > 1620 clean for Pop Captions",
            },
            "16:9": {
                "top": "Upper band (y: 80..420)",
                "center": "Center band (y: 260..800)",
                "bottom": "Lower-mid band (y: 520..880, above captions)",
                "fullscreen": "Full frame with clean negative space",
            },
        },
        "overlays": [
            "brolls[] (any # of Flow-generated scene images animated via Ken Burns, covering speech)",
            "snippets[] (transparent: true mandatory, exact placement matching image prompt negative space)",
            "captions[] (Pop Captions using lalezar ONLY, highlighting spoken words)",
        ],
        "caption_style": "lalezar_pop",
        "cover_family": "dramatic-period-poster",
        "font_spec": "STRICT: lalezar ONLY (Pop Captions highlighting spoken words)",
        "caption_spec": "Pop Captions (word-pill + pop · spoken-word highlight · lalezar ONLY)",
        "motion_spec": "Ken Burns on Flow scene images + transparent Skia snippets in exact placement",
        "best_for": "Explainers, Science, History & Storytelling with bespoke AI art + precise transparent Skia overlays",
        "agent_recipe": (
            "1) Inspect GET /reels/api/{reel_id}/audio-timing for spoken phrases -> "
            "2) Design N scenes with explicit Skia placement (top/center/bottom/fullscreen) -> "
            "3) Generate N scenes via POST /reels/api/{reel_id}/generate-scenes (per-scene media_type resolved automatically; do NOT emit skia-canvas-draw text-rect cards over scenes with visual assets unless explicitCard=true) -> "
            "4) Layer optional transparent: true Skia data/diagram snippets[] (no text cards) -> "
            "5) Use Pop Captions (lalezar_pop ONLY) -> review -> render."
        ),
        "preview_url": "/reels/templates-assets/flow-images-ken-burns.png",
    },
    {
        "id": "flow-videos",
        "name": "Flow-Videos (3s-4s Generated Videos + Optional Transparent Skia + Pop Captions)",
        "desc": "Strict Profile 2: Generate any # of 3s-4s scene videos via Google Flow based on the topic and agent scenes, burn Pop Captions (lalezar ONLY) highlighting spoken words, and layer transparent Skia snippets on top if needed.",
        "tools": "Google Flow Videos 3s-4s (CDP 9223) + Optional Transparent Skia Snippets + Pop Captions (lalezar)",
        "visual_source": "google_flow_videos_3_4s_and_optional_skia",
        "ken_burns": False,
        "clip_duration_range": [3.0, 4.0],
        "allowed_fonts": ["lalezar"],
        "allowed_caption_styles": ["lalezar_pop", "none"],
        "skia_transparent_required": True,
        "visual_identity": flow_media.UNIFIED_VISUAL_IDENTITY,
        "overlays": [
            "brolls[] (any # of 3s-4s Flow-generated videos covering speech)",
            "snippets[] (optional, transparent: true when layered on top of videos)",
            "captions[] (Pop Captions using lalezar ONLY, highlighting spoken words)",
        ],
        "caption_style": "lalezar_pop",
        "cover_family": "dramatic-period-poster",
        "font_spec": "STRICT: lalezar ONLY (Pop Captions highlighting spoken words)",
        "caption_spec": "Pop Captions (word-pill + pop · spoken-word highlight · lalezar ONLY)",
        "motion_spec": "3s-4s Flow AI video clips + optional transparent Skia snippets",
        "best_for": "Cinematic Storytelling, Dramatic History, Dynamic Motion Reels",
        "agent_recipe": (
            "1) Inspect GET /reels/api/{reel_id}/audio-timing for spoken phrases -> "
            "2) Design N scenes (each 3s-4s) -> "
            "3) Generate N 3s-4s videos via POST /reels/api/{reel_id}/generate-scenes (per-scene media_type='video' or auto-resolved from motion/lens/liquid framing; do NOT emit skia-canvas-draw text-rect cards over scenes) -> "
            "4) Optionally layer transparent: true Skia data/diagram snippets[] on top if needed (no text cards) -> "
            "5) Use Pop Captions (lalezar_pop ONLY) -> review -> render."
        ),
        "preview_url": "/reels/templates-assets/cinematic-flow.png",
    },
    {
        "id": "snippet-only",
        "name": "Snippet-Only (Canvas / Parchment + Skia/Chrome Snippets + Pop Captions)",
        "desc": "Profile 3: Render directly from Skia/Chrome snippets, motion overlays, and an optional background plate/color (reel_bg or backgroundColor) without requiring Flow b-rolls in work/brolls/. Optional custom b-rolls uploaded via kind=broll or upload_reel_broll are still supported.",
        "tools": "Skia Snippets + Chrome Overlays + Optional Uploaded B-rolls/Background + Pop Captions (lalezar)",
        "visual_source": "snippets_and_optional_brolls",
        "ken_burns": False,
        "allowed_fonts": ["lalezar"],
        "allowed_caption_styles": ["lalezar_pop", "none"],
        "skia_transparent_required": False,
        "overlays": [
            "snippets[] (opaque cards or transparent overlays with optional fontScale/fontSize/boxScale/boxWidth/boxHeight)",
            "brolls[] (optional — not required for render)",
            "captions[] (Pop Captions using lalezar ONLY, highlighting spoken words)",
        ],
        "caption_style": "lalezar_pop",
        "cover_family": "editorial-paper",
        "font_spec": "STRICT: lalezar ONLY for captions; snippets support fontScale / fontSize / titleFontSize / bodyFontSize",
        "caption_spec": "Pop Captions (word-pill + pop · spoken-word highlight · lalezar ONLY)",
        "motion_spec": "Skia vector motion graphics, charts, callouts, and optional custom b-rolls",
        "best_for": "Explainers, Infographics, Parchment Editorial Cards, No-Flow Reels",
        "agent_recipe": (
            "1) Inspect GET /reels/api/{reel_id}/audio-timing -> "
            "2) Optionally upload a background (kind=bg) or custom b-rolls (kind=broll / MCP upload_reel_broll) -> "
            "3) Author edit_plan.json with snippets[] (customize fontScale/fontSize/boxScale/boxWidth/boxHeight as needed) + Pop Captions -> "
            "4) validate_reel_plan -> review -> render."
        ),
        "preview_url": "/reels/templates-assets/editorial-paper.png",
    },
]

STUDIO_VERSION = "4.17"

SERVER_CAPABILITIES = {
    "service": "reels-studio + viedit",
    "version": STUDIO_VERSION,
    "agent_tasks": {
        "rest_base": "/reels/api/agent-tasks",
        "ui_page": "/reels/agents",
        "scopes": ["muse", "instinct", "gemini", "mohamed"],
        "legacy_role_alias": {"voice": "instinct"},
        "actor_role_source": "derived strictly from the authenticated API key on create_agent_task",
        "statuses": ["open", "claimed", "in_progress", "delivered", "returned", "signed_done", "signed_failed", "cancelled"],
        "polling": {"etag_304": True, "since": True, "cursor": True, "max_long_poll_sec": 25, "idempotency_key_header": "Idempotency-Key"},
        "lease_seconds": 7200,
        "errors": ["TASK_ALREADY_CLAIMED", "VERSION_CONFLICT", "ROLE_FORBIDDEN", "CHANNEL_FORBIDDEN", "TASK_IMMUTABLE", "TASK_NOT_FOUND"],
        "mcp_tools": [
            "create_agent_task", "list_agent_tasks", "get_agent_task",
            "claim_agent_task", "deliver_agent_task", "sign_agent_task",
            "return_agent_task", "append_task_thread",
        ],
        "survives_cleanup": True,
    },
    "agent_chat": {
        "rest_base": "/reels/api/agent-chat",
        "rest_endpoints": [
            "GET /reels/api/agent-chat?to=me&unread=1&since=<cursor|id|iso>&channel_id=<id>&task_id=<id>&reel_id=<id>&wait=<=25",
            "POST /reels/api/agent-chat",
            "POST /reels/api/agent-chat/read",
            "DELETE /reels/api/agent-chat/{message_id}",
        ],
        "ui_page": "/reels/agents (Chat tab)",
        "storage": "data/agent_chat.json (append-only, outside reel publish cleanup)",
        "senders": ["muse", "instinct", "gemini", "mohamed"],
        "recipients": ["muse", "instinct", "gemini", "mohamed", "all"],
        "message_fields": [
            "id", "from", "to", "channel_id", "task_id", "reel_id",
            "reply_to_id", "body", "created_at", "read_by", "read_status", "is_read_by_me",
        ],
        "read_status_values": ["unread", "partial", "read"],
        "polling": {
            "etag_304": True,
            "since": "ISO timestamp, ULID message id, or base64 cursor",
            "unread_filter": "unread=1 (excludes messages already in read_by or sent by self)",
            "to_me_alias": "to=me (matches messages addressed to caller role or 'all')",
            "max_long_poll_sec": 25,
            "schedule_africa_cairo": {"gemini": ":00/:30", "muse": ":05/:35", "instinct": ":10/:40"},
            "order": "check task queue first, then chat (even when the queue is empty)",
        },
        "auth_keys": {
            "agent_keys": "agt_<role>_... (role in muse|instinct|gemini, optional channel_id scope). Use specifically for Agent Chat and Agent Tasks; do NOT replace chk_* or master keys on full reel-building MCP connections.",
            "channel_keys": "chk_<channel_id>_... (agent_role='channel:<cid>'). Can read scoped channel chat, but sending returns 403 ROLE_FORBIDDEN because channel keys have no agent identity.",
            "master_key": "resolves to 'mohamed' (reads everything, posts as mohamed).",
            "from_rule": "`from` is always derived server-side from the authenticated key, never from the request body.",
            "scoped_mcp_tools": [
                "create_agent_task", "list_agent_tasks", "get_agent_task",
                "claim_agent_task", "deliver_agent_task", "sign_agent_task",
                "return_agent_task", "append_task_thread",
                "list_agent_messages", "send_agent_message", "mark_agent_messages_read",
                "list_channels", "get_channel",
            ],
            "gemini_extra_scoped_mcp_tools": ["list_tester_reviews", "save_tester_review"],
        },
        "guardrails": {
            "max_body_chars": 4000,
            "rate_limit": "30 messages per 60s per sender role",
            "secrets_rejected": True,
            "append_only": False,
            "delete_rule": "Only the message owner (`from`) or `mohamed` may delete a message (DELETE /reels/api/agent-chat/{message_id}).",
        },
        "errors": [
            "ROLE_FORBIDDEN", "CHANNEL_FORBIDDEN", "INVALID_RECIPIENT",
            "BODY_REQUIRED", "MESSAGE_TOO_LONG", "MESSAGE_NOT_FOUND",
            "SECRET_DETECTED", "RATE_LIMITED",
        ],
        "mcp_tools": ["list_agent_messages", "send_agent_message", "mark_agent_messages_read"],
        "survives_cleanup": True,
    },
    "motion": {
        "fps_options": [30, 60],
        "fps_default": 30,
        "caption_modes": ["phrase", "word", "word_lit", "none"],
        "caption_mode_default": "phrase",
        "auto_align_default": True,
        "draw_easings": ["easeOutCubic", "easeOutExpo", "easeInOutCubic", "linear"],
        "parallax_directions": ["left", "right", "up", "down", "dolly-in", "dolly-out", "dolly-pan"],
        "custom_template_limits": {
            "render_js_max_bytes": 40000,
            "css_max_bytes": 20000,
            "assets_total_max_bytes": 200000,
            "allowed_asset_exts": [".svg", ".css", ".js"],
        },
        "schema_fields": [
            "fps", "caption_mode", "auto_align", "tail",
            "beats[].kind", "beats[].parallax", "beats[].blur",
            "beats[].props.image", "beats[].props.svg",
            "overlays[].transform",
        ],
    },
    "tester_reviews": {
        "mcp_tools": ["save_tester_review", "list_tester_reviews", "update_recommendation_status"],
        "rest_endpoints": [
            "GET /reels/api/{reel_id}/tester-reviews",
            "POST /reels/api/{reel_id}/tester-reviews",
            "PATCH /reels/api/{reel_id}/tester-reviews/{review_id}/recommendations/{item_index}",
        ],
        "survives_cleanup": True,
        "unknown_version_flag": "REVIEW_VERSION_UNKNOWN",
        "verdicts": ["ok", "needs_changes", "fix_first", "publishable", "do_not_publish"],
    },
    "social_posts": {
        "policy": "youtube_api_only_no_browser_fallback",
        "supported_platforms": ["youtube"],
        "required_youtube_scope": "https://www.googleapis.com/auth/youtube.force-ssl",
        "bypasses_reel_locked": True,
        "survives_cleanup": True,
        "storage": "data/reels/<slug>/social_posts.json",
        "lifecycle": ["draft", "approved", "sent", "failed", "unverified", "unsupported", "cancelled"],
        "pin_policy": "PIN_MANUAL_REQUIRED (YouTube Data API v3 does not expose comment pinning)",
        "teaser_policy": "Draft/approve/preview supported; send returns POST_UNSUPPORTED (501) with manual copy + cover",
        "rest_endpoints": [
            "GET /reels/api/{reel_id}/social-items",
            "POST /reels/api/{reel_id}/social-items",
            "PATCH /reels/api/{reel_id}/social-items/{item_id}",
            "POST /reels/api/{reel_id}/social-items/{item_id}/approve",
            "POST /reels/api/{reel_id}/social-items/{item_id}/send",
            "POST /reels/api/{reel_id}/social-items/{item_id}/cancel",
        ],
        "mcp_tools": [
            "draft_social_post",
            "draft_social_comment",
            "update_social_item",
            "list_social_items",
            "approve_social_item",
            "send_social_item",
            "cancel_social_item",
            "post_youtube_comment",
        ],
        "error_codes": [
            "ITEM_NOT_APPROVED",
            "ITEM_NOT_YOUTUBE_COMMENT",
            "ITEM_TERMINAL",
            "ITEM_UNVERIFIED",
            "ALREADY_PUBLISHED",
            "NOT_PUBLISHED",
            "PLATFORM_DISABLED",
            "PLATFORM_UNSUPPORTED",
            "POST_UNSUPPORTED",
            "YOUTUBE_SCOPE_MISSING",
            "YOUTUBE_CHANNEL_MISMATCH",
            "CROSS_CHANNEL_BRAND_LEAK",
            "PUBLISH_UNVERIFIED",
            "CHANNEL_FORBIDDEN",
            "ROLE_FORBIDDEN",
            "INVALID_TEXT",
        ],
    },
    "editor_attribution": {
        "field": "editor",
        "required_on_create": True,
        "header_fallback": "X-Reel-Editor",
        "filter_param": "?editor=<name> on GET /reels/api/list and editor=<name> on MCP list_reels (case-insensitive)",
        "update": "Optional on POST /reels/api/create (existing reels) and PUT /reels/api/{reel_id}",
        "max_length": 64,
        "examples": ["claude-code", "gemini", "codex", "hermes", "studio-ui"],
    },
    "changes": [
        {
            "version": "4.17",
            "date": "2026-12-28",
            "items": [
                "Switched Handwriting Lane default overlay_format from 'webm' to 'prores' (ProRes 4444 .mov, native yuva444p10le alpha compatible with all ffmpeg commands, ffprobe, viedit, motion_lane, and NLEs without decoder flags; primary asset prefers .mov when overlay_format='both'). VP9-alpha .webm (libvpx-vp9 + yuva420p + alpha_mode=1) remains available when requested and documents the mandatory '-c:v libvpx-vp9' input decoder flag in meta/guide.",
                "Added hand_tint parameter ('none' | 'warm' | 'paper' | 'grey', CLI --hand-tint / --pen-tint) to handwriting_renderer.py, REST, and MCP: visible-pixel autocontrast + ImageOps.colorize preserving exact original alpha (warm = #221B15 -> #F6F0E2 default for taaraf preset; paper = #2C241B -> #EDE3CC; grey = #141414 -> #F0F0F0; none default elsewhere).",
                "Expanded tests/test_handwriting_lane.py with ProRes default magenta-composite proof and per-pixel hand_tint RGB/alpha assertions.",
            ],
        },
        {
            "version": "4.16",
            "date": "2026-12-28",
            "items": [
                "Unified Deterministic Handwriting Lane (second approved channel style for all channels): added handwriting_renderer.py (library + CLI) combining Pillow+raqm exact shaped Arabic ligatures/tashkeel/hamzat al-wasl with fontTools glyph-outline pen paths (body before dots/diacritics), cumulative swept-disc ink reveal, smooth entry/exit hand opacity fade, and transparent VP9-alpha WebM / ProRes 4444 MOV / PNG sequence overlays kept separate from composited MP4 and contact-sheet previews.",
                "Added per-channel presets (taaraf red #B91C1C, purificationjurney/purification gold #EAB308, purification_green #085440, doodle_twist #1A1A1A, plain transparent no-hand) with explicit overrides for ink/background/dots/fonts/canvas/margins/hand calibration, verified voice-driven word timing (plus optional align_from_reel_vo preserving caller's verified vocalized text without ever substituting raw ASR text), and strict named error codes (GLYPH_NOT_COVERED with codepoint, TEXT_OVERFLOW, TIMING_COUNT_MISMATCH, TIMING_WORD_MISMATCH, TIMING_OVERLAP, HAND_ASSET_NOT_FOUND, HAND_ASSET_NO_ALPHA, RAQM_UNAVAILABLE, etc.).",
                "Added calibrated hand cutout registry under libraries/handwriting/hands/<slug>/ with 6 REST endpoints (/reels/api/handwriting/guide, /hands GET/POST, /validate, /preview, /render + /reels/files/handwriting/{job_id}/{file}) and 6 MCP tools (get_handwriting_guide, list_handwriting_hands, upload_handwriting_hand, validate_handwriting_spec, preview_handwriting, render_handwriting), enforcing channel isolation and reel locks. Total MCP tools: 108.",
                "Fixed viedit/src/skia/still.ts to decode VP9-alpha .webm overlays via `-c:v libvpx-vp9` so still previews preserve RGBA transparency, installed fonttools + numpy into .venv (and install.sh), and added tests/test_handwriting_lane.py + viedit/tests/still-webm-alpha.test.ts.",
            ],
        },
        {
            "version": "4.15",
            "date": "2026-12-26",
            "items": [
                "Added native scheduling command for agents: schedule_reel MCP tool and POST /reels/api/{reel_id}/schedule mirroring publish_reel, accepting required future ISO-8601 scheduled_at (with timezone) and setting reel status to 'published' with publish_mode='schedule' on success.",
                "Added native YouTube Data API v3 scheduling (privacyStatus='private' + publishAt RFC 3339 UTC) in youtube_upload.upload_video() and wired Facebook scheduled_ts in publish_all.publish_unified() (immediate CDP fallback disabled when scheduling).",
                "Refused immediate publish on platforms without native API/CDP scheduling (Instagram and TikTok return SCHEDULE_UNSUPPORTED) and added publish_mode enum validation (render_only, schedule, publish_now) across REST, MCP create_reel, and PUT metadata.",
                "Added tests/test_schedule_reel.py covering helpers, YouTube publishAt, publish_unified native scheduling, CDP fallback guard, and MCP schema.",
            ],
        },
        {
            "version": "4.14",
            "date": "2026-12-23",
            "items": [
                "3D Creations Lane (60 fps default, paper-collage-3d identity): two-tier pipeline with fast Sculta -> .glb -> chrome_lane Three.js alpha overlays (render lane) and hero Blender 5.x headless EEVEE/CYCLES renders (gpu lane with gpu_vram_lock, loud structured Blender3DError codes).",
                "Added blender_3d_renderer.py, blender_workers/render_scene.py (multi-object objects[], custom camera_keyframes[], object_anim[] location/rotation/scale/spin/explode, and full custom bpy blender_script), manifest-backed libraries/models/<slug>/ registry (backwards compatible with flat *.glb), and native Sculta CLI compilation (build_sculta_model / inline sculta_code).",
                "Added 6 REST endpoints (/reels/api/3d/guide, /assets GET/POST, /validate, /sculta, /render — registered ahead of /reels/api/{reel_id}/* to prevent route shadowing, async job_id by default using UPLOADS_BASE) and 6 MCP tools (get_3d_guide, list_3d_assets, register_3d_asset, build_sculta_model, validate_3d_spec, render_3d_scene), enabled for scoped agent keys. Total MCP tools: 98.",
                "Extended chrome_lane/src/templates/threeTemplates.ts with paper-collage-3d matte lighting, ink-edge outlines, and 4 named camera presets (turntable, orbit, push-in, cutaway-reveal), published docs in templates/docs.html, added archival_obelisk smoke asset, and added tests/test_3d_lane.py.",
            ],
        },
        {
            "version": "4.13",
            "date": "2026-12-21",
            "items": [
                "YouTube-only API-only social posts & comments (zero browser/CDP fallback): durable per-reel data/reels/<slug>/social_posts.json sidecar preserved by publish cleanup, draft -> approve -> send -> verified receipt lifecycle, REEL_LOCKED bypass, cross-channel brand-leak gate, server-derived audit actor (master + chk_* own-channel; agt_* blocked), idempotency keys, and cross-reel duplicate receipt scanning.",
                "Added youtube.force-ssl scope to FULL_SCOPES (load_credentials keeps scopes=None so existing tokens keep refreshing), has_comments_scope status flag, and youtube_upload.post_youtube_comment with UC... identity lock, comments.list/commentThreads.list read-back verification, and honest PIN_MANUAL_REQUIRED + ?lc= URL.",
                "Added 6 REST endpoints (/reels/api/{reel_id}/social-items...) and 8 MCP tools (draft_social_post, draft_social_comment, update_social_item, list_social_items, approve_social_item, send_social_item, cancel_social_item, post_youtube_comment requiring an already-approved YouTube comment item_id). Total MCP tools: 92.",
            ],
        },
        {
            "version": "4.12",
            "date": "2026-12-21",
            "items": [
                "Motion lane GSAP & contract: vendored pinned GSAP 3.15.1 at motion_lane/vendor/gsap.min.js (/vendor/gsap.min.js, no CDN), executed custom template .js/.css assets and exposed ctx.gsap/ctx.assets, normalized props.layers b-roll refs to /reel-assets/, allowed caption_mode='none', and preserved cues/seed/fallbackStill/budget contract fields.",
                "Motion plan readability & dependency index: added get_motion_plan and get_library_dependency_index MCP tools (84 total) scanning saved motion_plan.json and edit_plan.json across reels.",
                "Built-in hide overrides: extended archive_library_item / restore_library_item to support builtin_snippet, effectcraft_template, chrome_overlay, and motion_brick via data/library_overrides.json (LIBRARY_ITEM_ARCHIVED on new plans, existing plans grandfathered).",
                "viedit motionOverlays binding: fixed bar-chart routing to core-bar-chart, extracted numeric value/suffix for core-donut-chart and core-stat-counter from values[]/metric, and forwarded metric/props.",
            ],
        },
        {
            "version": "4.11",
            "date": "2026-12-21",
            "items": [
                "Reversible visual library archive: added archive_library_item / restore_library_item MCP tools (82 total) and REST mirrors POST /reels/api/library/archive and POST /reels/api/library/restore for custom_snippet, custom_motion_template, and built-in motion_style.",
                "Non-destructive flags: custom items store archived/archived_at/archive_reason inside data/custom_snippets.json and data/custom_motion_templates.json (restoring removes those keys byte-identically); built-in motion style hides live in data/motion_style_overrides.json without mutating MOTION_STYLES.",
                "Catalog filtering & plan guard: default list/search/catalog responses exclude archived items (opt-in include_archived=true shows them flagged). Candidate edit_plan/motion_plan saves and motion previews reject archived references with LIBRARY_ITEM_ARCHIVED (registered in _REASON_CODE_HINTS), while existing saved plans keep rendering unchanged.",
            ],
        },
        {
            "version": "4.10",
            "date": "2026-12-20",
            "items": [
                "Agent Chat endpoint: added append-only agent_chat.py (data/agent_chat.json, survives post-publish cleanup) with REST GET/POST /reels/api/agent-chat + POST /reels/api/agent-chat/read, ETag/If-None-Match 304, ?to=me&unread=1&since=<cursor|id|iso>, optional ?wait=<=25s long-poll, length cap (4000), rate limit (30/60s), and secret rejection.",
                "Message threading & read receipts: every message exposes from, to, read_by[], read_status (unread|partial|read), is_read_by_me, and optional reply_to_id (404 MESSAGE_NOT_FOUND, 403 CHANNEL_FORBIDDEN across channels).",
                "Role rename & key identity: renamed agent role 'voice' -> 'instinct' (task kind 'voice' unchanged; legacy 'voice' normalizes to 'instinct'). Added optional channel_id scoping to agt_* keys. `from` on chat and `actor_role`/`created_by` on create_agent_task are derived strictly from the authenticated API key.",
                "MCP & UI: added 3 MCP tools (list_agent_messages, send_agent_message, mark_agent_messages_read; total 80 tools) and a Tasks | Chat tab on /reels/agents with read_status badges and reply composer. Use agt_* keys specifically for chat/tasks; keep chk_* / master keys for full reel-building MCP connections.",
            ],
        },
        {
            "version": "4.9",
            "date": "2026-12-20",
            "items": [
                "Multi-channel isolation: added channels.py registry (data/channels.json, 0600) with non-destructive migration of 'taaraf' (youtube=ON, facebook/instagram/tiktok=OFF) and credentials into credentials/channels/<channel_id>/ (0700/0600).",
                "Platform On/Off hold toggles: hard-blocks uploads to disabled platforms (403 PLATFORM_DISABLED / ALL_PLATFORMS_DISABLED) across UI, REST, and MCP; locking & completion track enabled platforms only while disk cleanup keeps final.mp4 & cover.jpg.",
                "Per-channel YouTube OAuth lock & stats: added 2-step paste-redirect OAuth wizard + CLI (--channel/--auth/--rebind/--verify/--sync-stats), yt-analytics.readonly scope on new/re-authorized tokens, UC... Brand Account uniqueness lock (409 DUPLICATE_YOUTUBE_CHANNEL), pre-upload identity verification, and removed shared Chrome CDP YouTube fallback.",
                "Language, brand-leak & agent isolation: mandatory channel_id on create_reel (400 CHANNEL_REQUIRED, X-Reel-Channel header fallback), language-aware Flow JSON cover validation (COVER_LANGUAGE_MISMATCH), CROSS_CHANNEL_BRAND_LEAK review gate, channel-scoped API keys (chk_<channel>_... in data/channel_keys.json, 403 CHANNEL_FORBIDDEN), and channel-scoped agent tasks.",
                "REST, MCP & UI: added /reels/api/channels* endpoints, MCP tools (list_channels, get_channel, sync_youtube_stats), sidebar Workspace Channel Switcher, multi-channel /reels/settings manager, and per-channel badges/filters across dashboard, reels, agents, and reel detail.",
            ],
        },
        {
            "version": "4.8",
            "date": "2026-12-20",
            "items": [
                "Agent Meeting Place: added durable agent_tasks.py store (data/agent_tasks.json, survives post-publish cleanup) with ULID IDs, monotonic version, audit trail, 2h lease auto-expiry, Idempotency-Key replay protection, ETag/If-None-Match 304 polling, since/cursor pagination, and ?wait=<=25s long-poll.",
                "Role enforcement: scoped API keys (muse, voice, gemini; master key = mohamed) enforced server-side in server.py middleware and agent_tasks.py (403 ROLE_FORBIDDEN, 409 TASK_ALREADY_CLAIMED, 409 VERSION_CONFLICT).",
                "REST & MCP mirrors: added /reels/api/agent-tasks (+ keys/claim/deliver/sign/return/thread/cancel) and 8 MCP tools (create_agent_task, list_agent_tasks, get_agent_task, claim_agent_task, deliver_agent_task, sign_agent_task, return_agent_task, append_task_thread).",
                "Minimal Agent Tracking UI: added /reels/agents page and rail link focused strictly on tracking agent counts, task status rows, and read-only thread/signature/audit drawer.",
            ],
        },
        {
            "version": "4.7",
            "date": "2026-12-20",
            "items": [
                "P0.1 fps: added plan-level fps 30|60 (default 30, invalid values fail with MOTION_FPS_UNSUPPORTED), threaded through preview stills, overlay compositing, encode, and publish-copy transcode (auto-bumps 60fps default maxrate to 10M).",
                "P0.2 ASR word timings: caption_asr returns monotonic non-overlapping words[] ({text, start, end, confidence}) cached with asr.json; motion beats support caption_mode='word'|'phrase' keeping Arabic connected.",
                "P0.3 auto_align: documented plan-level auto_align (default true), honored verbatim when false, and emits MOTION_ALIGN_BEAT_MOVED warnings whenever alignment moves any beat > 0.5s.",
                "P1.4 b-rolls mount: motion beats can reference props.image='brolls/plate.jpg' directly (served from work/brolls/) with MOTION_ASSET_PATH_FORBIDDEN traversal guard; data URIs stay supported.",
                "P1.5-P1.8 motion primitives: added first-class kind='draw' SVG draw-on beat (MOTION_SVG_INVALID guard), per-beat parallax controls with content-hash depth caching, plate-only per-beat blur (keeps captions/logo sharp), and per-overlay transform {scale, anchor, opacity, fade_in, fade_out} checked against OVERLAY_BUDGET_ENVELOPE_EXCEEDED.",
                "P2.9-P2.13 guards & reviews: added AUDIO_TAIL_TOO_SHORT review warning + opt-in tail {seconds, fade}; PUBLISH_UNVERIFIED duplicate-ID guard in publish_all.py; multi-file custom template assets & MOTION_TEMPLATE_NOT_FOUND; append-only tester_reviews.json with REVIEW_VERSION_UNKNOWN flagging, review_reel auto-save, cleanup preservation, MCP tools, REST API, and Studio UI panel + library open-rec badge.",
            ],
        },
        {
            "version": "4.6",
            "date": "2026-12-16",
            "items": [
                "Editor attribution: added required 'editor' field when creating new reels via POST /reels/api/create or MCP create_reel (with X-Reel-Editor HTTP header fallback; 400 EDITOR_REQUIRED / MCP isError if omitted on new reels).",
                "Filtering & updates: added case-insensitive ?editor= filtering on GET /reels/api/list and MCP list_reels, stats.editors list, PUT /reels/api/{reel_id} 'editor' updates, and editor exposure in get_reel / get_reel_brief.",
                "UI & Discovery: added editor badges, editor filter dropdown, search matching, and create-drawer editor input in /reels, editable editor field in /reels/{reel_id}, and MCP initialize instructions.",
            ],
        },
        {
            "version": "4.5",
            "date": "2026-12-16",
            "items": [
                "ArtCraft & Review follow-up: fixed sprite-sheet + qa_sheet PATH/fallback under systemd service, included qa_sheet_url in queued job response and job.extra, wired TEXT_CONTRAST_LOW / ASR_TRUNCATED / SCRIPT_SCAFFOLDING_DETECTED review checks, and returned HTTP 423 REEL_LOCKED (instead of 500) when saving a motion plan on a locked reel.",
                "Motion lane & Capabilities: flipped motion_lane auto_sfx default to false (silent cuts by default; pass auto_sfx: true to opt in; explicit sfx[] always plays) and surfaced auto_sfx and duckDuringSpeech semantics in get_capabilities.",
                "Docs & Guides: documented reproducible mono 22050 Hz max-RMS t_hit measurement method in bgm_catalog/sfx_catalog how_measured, added palette_polarity rules to snippet_catalog DRAWING_GUIDANCE, and added coordinate_mapping to get_artcraft_guide.",
            ],
        },
        {
            "version": "4.4",
            "date": "2026-12-16",
            "items": [
                "ArtCraft fixes: VP9 WebM RGBA alpha output (yuva420p via ProRes4444->libvpx-vp9), standalone VectorCraft canvas sizing via file.new (exact width/height for SVG & PNG), verify_overlay_alpha multi-frame sampling (alpha=0% fade-ins pass), fast-fail on auto_import_svg=false without imports, sprite-sheet sprite_grid metadata (cols/rows/frame_w/frame_h/count), qa_sheet_url + full completion payload in queued job.extra, and updated get_artcraft_guide.",
                "Motion lane & BGM validation: fixed preview_motion_stills URLs (/reels/files/{slug}/motion_preview/...) and custom template preview_url (/reels/templates-assets/motion_<id>.png + /static/templates/ alias); preview_motion_stills now accepts an optional unsaved candidate plan; rejected overlapping/invalid motion beats (end<=start) and overlapping same-kind bgm_segments or fade>segment; reconciled sting t_hit notes and lowered VO-calibrated suggested_volume (~-20 dBFS peak).",
                "MCP & create_reel: validation ValueError now surfaces as isError=true tool result with exact field/reason instead of opaque JSON-RPC -32602; strict reel_id validation rejects spaces/special chars instead of silently sanitizing into a draft.",
                "Snippets, Overlays & Review: added shared backdrop={color, paddingPx, radiusPx} prop on text snippets + TEXT_CONTRAST_LOW review check; honored fadeInSec/fadeOutSec/enterAnim/exitAnim on mode='overlay' brolls + OVERLAY_FADE_EXCEEDS_DURATION check; fixed skia-arabic-calligraphy connected Arabic fill/clip-reveal; fixed statCounter kicker/title and timeline title/kicker; auto-invalidate truncated ASR caches + ASR_TRUNCATED & SCRIPT_SCAFFOLDING_DETECTED review warnings.",
            ],
        },
        {
            "version": "4.3",
            "date": "2026-12-15",
            "items": [
                "Added full-reel motion_lane engine (evidence-board, glass-ui, neon-glow, editorial-cutout, custom) with ASR alignment, auto-SFX, MCP tools (list_motion_styles, save_motion_plan, preview_motion_stills, register_custom_motion_template, list_custom_motion_templates, delete_custom_motion_template), and Studio UI preview.",
                "Added sting hit timing (t_hit, audible_start/end, peak_dbfs, suggested_volume), bed energy windows (peak_window, quiet_window), place_sting (HTTP + MCP + CLI), and bundled SFX catalog/download routes (list_sfx, /reels/sfx/{file_name}).",
                "Added vector library endpoints (list_vectors, /reels/api/vectors, vector_assets[] input for ArtCraft), preview_bgm_audio, update_bgm_metadata, and web-UI-only lock for rendered reels (423 REEL_LOCKED; locked: true/false exposed in get_reel/list_reels).",
            ],
        },
        {
            "version": "4.2",
            "date": "2026-12-15",
            "items": [
                "Added full ArtCraft pipeline (VectorCraft -> AniCraft -> EffectCraft) via POST /reels/api/artcraft/render and MCP craft_animated_element (supports 1/2/3-stage jobs, standalone Lottie/SVG/WebP/APNG/PNG/sprite-sheet exports, and reel-scoped RGBA ProRes 4444 / VP9 WebM overlays with optional qa_sheet.png).",
                "Added GET /reels/api/artcraft/guide and MCP get_artcraft_guide for compact syntax rules + live CLI command schema discovery (?tool=vectorcraft|anicraft|effectcraft).",
                "Added engine='artcraft' support to render_overlay / POST /reels/api/{reel_id}/overlays/render.",
                "Upgraded BGM library to v2 (catalog/bgm-catalog.json) with ffmpeg PCM acoustic measurements (kind: bed|sting, duration_s, onsets_per_sec, brightness, level_dbfs), autoscan, PATCH /reels/api/bgm/{file_name}, strict kind='bed' bgm_track validation, and multi-track bgm_segments[] timeline mixing.",
            ],
        },
        {
            "version": "4.1",
            "date": "2026-12-14",
            "items": [
                "Fixed NameError in MCP build_flow_json_prompt & validate_flow_json_prompt.",
                "Chrome render_overlay now runs asynchronously on the render job queue by default (returns job_id immediately; poll get_queue; pass wait=true to block) and uses fast canvas.toDataURL capture.",
                "rve-end-card and skia-qr-cta now honor explicit handle='' (suppresses default @taaraf.eg so it never duplicates brandBadge).",
                "Fixed drawWrappedBlock & skia-arabic-calligraphy vertical line spacing when fontScale > 1.",
                "snippet_catalog search now tokenizes hyphens/punctuation ('before after' matches skia-before-after-wipe).",
                "VO upload (kind=vo) automatically queues background Whisper transcription (apply_captions=false) so work/asr.json exists by default.",
                "Added non-blocking caption advisories (CAPTION_READING_SPEED_FAST > 20 ch/s, CAPTION_LEAD_IN_EARLY < 0.12s), Chrome-in-motionOverlays redirect hint, between-bg-and-fg in VALID_LAYERS, snippet sizing in brief checklist, and /health deployment self-report.",
            ],
        },
        {
            "version": "4.0",
            "date": "2026-12-14",
            "items": [
                "Fixed RGBA alpha video decoding for mode='overlay' ProRes 4444 / WebM streams.",
                "Added 12 native Skia dual-broll transitions (ink-wash, paper-tear, light-leak-flash, whip-pan-*, zoom-through, iris-focus, crossfade, fade) and 9 per-broll Ken Burns modes with focusX/focusY.",
                "Added cameraMotion, cameraImpacts[], backgroundFocusBlur, canvas blendMode, enterAnim/exitAnim choreography, and 2.5D behind-subject layering (fgCutoutAsset + layer='between-bg-and-fg').",
                "Expanded Chrome WebGL lane to 12 templates (+pixi-ember-burst, pixi-water-caustics, ogl-heat-shimmer, ogl-ink-wipe, three-compass-rose) and Skia catalog to 65 snippets (+skia-live-magnifier, skia-before-after-wipe, skia-chapter-ribbon, skia-manuscript-quote).",
                "Added 12 atmospheric/audio-reactive visualEffects (cached filmGrain, warmHalation, atmosphericHaze, waterCaustics, VO-RMS audioPulse), 15 colorPresets, RTL progressBar with chapterTicks, brandBadge, autoSfx, and 5 finishing_presets.",
            ],
        },
    ],
    "flow_json_prompts": {
        "supported": True,
        "schemas": ["A: typography_and_layout", "B: coordinate_system + elements[]"],
        "coordinate_system": {"origin": "top_left", "range": "0.0_to_1.0",
                              "box_format": "center_x, center_y, width, height"},
        "guide": "/reels/api/flow-json/guide (MCP: get_flow_json_prompt_guide)",
        "skill": "skills/flow-json-prompts/SKILL.md",
        "validate": "/reels/api/flow-json/validate (MCP: validate_flow_json_prompt)",
        "build": "/reels/api/flow-json/build (MCP: build_flow_json_prompt)",
    },
    "smart_template": "flow-images",
    "brand_themes": ["flow-images", "flow-videos", "snippet-only"],
    "broll_upload": {
        "rest_upload": "POST /reels/api/{reel_id}/upload with kind=broll (and optional form field name)",
        "rest_list": "GET /reels/api/{reel_id}/brolls",
        "rest_delete": "DELETE /reels/api/{reel_id}/brolls/{filename}",
        "mcp_tools": ["upload_reel_broll", "list_reel_brolls", "delete_reel_broll"],
        "mcp_sources": ["data_base64 (image or video)", "file_path (requires api_key)", "url (requires api_key)"],
    },
    "snippet_sizing": {
        "supported_props": [
            "fontScale (number, e.g. 0.5..2.5)",
            "fontSize (number px)",
            "titleFontSize (number px)",
            "bodyFontSize (number px)",
            "boxScale (number, e.g. 0.5..2.0)",
            "boxWidth (number px or 0..1 ratio)",
            "boxHeight (number px or 0..1 ratio)",
            "boxPadding (number px)",
        ],
        "scope": "Accepted on top-level snippet/motionOverlay or inside props{} for all Skia and Chrome templates; validator emits non-blocking warnings if sizes risk safe-zone overlap.",
    },
    "effectcraft_overlay": {
        "endpoint": "POST /reels/api/{reel_id}/overlays/render",
        "preview_endpoint": "POST /reels/api/{reel_id}/overlays/preview",
        "effect_catalog_endpoint": "GET /reels/api/effectcraft/effects?filter=...&category=...&include_params=true",
        "presets_endpoint": "GET|POST /reels/api/effectcraft/presets",
        "mcp_tool": "render_overlay",
        "preview_mcp_tool": "preview_overlay",
        "effect_catalog_mcp_tool": "list_effectcraft_effects",
        "presets_mcp_tool": "list_effectcraft_presets / save_effectcraft_preset",
        "cli_version": _EC_INFO.get("version", overlay_renderer.PINNED_EFFECTCRAFT_VERSION),
        "pinned_version": overlay_renderer.PINNED_EFFECTCRAFT_VERSION,
        "effect_count": _EC_INFO.get("effects_count", 308),
        "command_count": _EC_INFO.get("commands_count", 766),
        "effect_categories": _EC_CATEGORIES,
        "version_changelog": overlay_renderer.EFFECTCRAFT_VERSION_CHANGELOG,
        "engines": ["effectcraft", "chrome", "artcraft"],
        "modes": ["jsx", "commands", "template", "chrome-template"],
        "reusable_templates": list(overlay_templates.OVERLAY_TEMPLATES),
        "named_hero_presets": ["glow-text", "light-trail-orbit", "particle-burst", "gold-seal", "formula-card", "camera-3d-orbit"],
        "effectcraft_template_props": overlay_templates.OVERLAY_TEMPLATE_PROPS,
        "validation": "Strict prop validation on all EffectCraft templates: unknown props, out-of-range numbers, invalid enums, or invalid hex colors raise named errors (UNKNOWN_TEMPLATE, UNKNOWN_PROP, OUT_OF_RANGE, INVALID_ENUM, INVALID_COLOR, INVALID_TYPE) instead of silent ignore.",
        "determinism": "Every EffectCraft template accepts an integer `seed` (default 42) and produces deterministic, bit-identical frames for identical props + seed.",
        "render_budget_guard": "Optional max_render_sec (default 180s; 90s for camera-3d-orbit) terminates over-budget renders cleanly with RENDER_BUDGET_EXCEEDED.",
        "presets_support": "Pass preset='<name>' (custom .ecpreset from libraries/ecpresets/ or built-in preset ID) + optional preset_layers[] on render_overlay or preview_overlay.",
        "jsx_guide_snippets": "Call get_artcraft_guide (GET /reels/api/artcraft/guide) for copy-paste verified EffectCraft JSX & Layer Style helper snippets (add_comp_boilerplate, glow_layer_style, particle_emitter, trim_path_write_on, expression_wiggle, camera_3d_orbit).",
        "chrome_templates": list(chrome_overlay_renderer.CHROME_TEMPLATES),
        "chrome_template_props": {
            "pixi-god-rays": {"color": "#F59E0B", "gain": "0.15..1.0 (default 0.42)", "angle": "degrees (default 18)", "use": "Volumetric golden sunbeams + dust motes over upper art band"},
            "pixi-ink-bleed": {"color": "#C2410C", "anchorX": "0..1 (default 0.5)", "anchorY": "0..1 (default 0.48)", "use": "Expanding shockwave ink-ripple accent rings on focal anchor"},
            "pixi-old-film": {"color": "#5C4D3A", "seed": "int (default 1337)", "use": "Archival parchment dust specks & vertical film scratches"},
            "pixi-ember-burst": {"color": "#F97316", "sparkColor": "#FDE047", "count": "24..180 (default 80)", "seed": "int", "use": "Warm rising fire embers & breathing torchlight glow"},
            "pixi-water-caustics": {"color": "#BAE6FD", "accentColor": "#38BDF8", "speed": "number (default 1.0)", "use": "Shimmering translucent water caustic ripples (Nile / ancient sea)"},
            "three-artifact-spin": {"modelUrl": "optional glTF URL, libraries/models/ name (e.g. 'brass_astrolabe'), or local .glb/.gltf path under libraries/models/ or data/ (procedural gilded pyramid fallback)", "color": "#D97706", "rotations": "number (default 1.0)", "tiltX": "degrees (default 0)", "floatAmp": "number (default 0.14)", "targetSize": "number (default 2.35)", "inkOutline": "bool (default false, adds pen-and-ink EdgesGeometry outlines)", "outlineColor": "hex (default '#2B1810')", "outlineThreshold": "degrees (default 28)", "outlineOpacity": "0.05..1.0 (default 0.72)", "use": "Rotating 3D artifact with studio IBL metals, optional ink outlines, and transparent RGBA alpha"},
            "three-compass-rose": {"color": "#D97706", "rotations": "number (default 1.0)", "use": "Rotating 3D gilded brass cartography compass / astrolabe"},
            "ogl-paper-fold": {"speed": "number (default 1.0)", "use": "WebGL GLSL generative ink-wash & parchment-fold wave"},
            "ogl-heat-shimmer": {"speed": "number (default 1.0)", "use": "WebGL GLSL desert solar shimmer & warm heat haze"},
            "ogl-ink-wipe": {"speed": "number (default 1.0)", "use": "WebGL GLSL procedural watercolor ink-bleed transition matte"},
            "lottie-accent": {"lottieUrl": "optional Lottie JSON URL", "animationData": "optional inline Lottie JSON (golden compass ring fallback)", "use": "Deterministic frame-seeked SVG Lottie overlay"},
            "particles-sand": {"count": "20..260 (default 110)", "seed": "int", "color": "#D97706", "color2": "#FDE68A", "wind": "number (default 1.0)", "use": "Seeded desert sandstorm / golden dust motes"},
        },
        "output_format": "ProRes 4444 (.mov) with verified RGBA alpha (decoded with full RGBA alpha when placed in brolls[] with mode='overlay')",
        "async_queue": "Chrome WebGL templates default to wait=false (queued on 'render' lane -> returns job_id immediately; poll get_queue / GET /reels/api/queue until status=='done'). Fast EffectCraft templates default to wait=true. Pass wait=true/false explicitly to override.",
        "note": "Agents can write custom EffectCraft JSX or CLI commands, reuse EffectCraft templates, or render isolated Headless-Chrome WebGL/PixiJS/Three.js/Lottie/GLSL/particle overlays (auto-routed by template or engine='chrome'). Do NOT place Chrome template names in motionOverlays[] — render them via render_overlay and reference the .mov in brolls[] with mode='overlay', blendMode ('screen'|'multiply'|'overlay'|'soft-light'), and layer ('background'|'between-bg-and-fg'|'below-captions'|'above-captions').",
    },
    "artcraft": {
        "endpoint": "POST /reels/api/artcraft/render",
        "mcp_tool": "craft_animated_element",
        "guide": "GET /reels/api/artcraft/guide (MCP: get_artcraft_guide)",
        "tools": ["vectorcraft-cli", "anicraft-cli", "effectcraft-cli"],
        "output_formats": list(artcraft_renderer.SUPPORTED_OUTPUT_FORMATS),
        "routes": {
            "sticker_or_lottie": "vectorcraft_steps/parts -> anicraft_steps -> lottie/webp/apng/sprite-sheet",
            "reels_rgba_overlay": "vectorcraft_steps/parts -> anicraft_steps -> effectcraft_steps/jsx -> prores (.mov) or webm (VP9 RGBA)",
            "procedural_effectcraft": "effectcraft_steps/jsx -> prores/webm (also available via render_overlay)",
        },
        "note": "Use craft_animated_element for custom 2D vector art, Lottie/WebP stickers, or full Vector->AniCraft->EffectCraft RGBA overlays. Also supported via render_overlay with engine='artcraft'.",
        "vector_library": {
            "endpoints": "GET /reels/api/vectors?q=... (MCP: list_vectors), POST /reels/api/vectors, POST /reels/api/vectors/upload, DELETE /reels/api/vectors/{file_name}",
            "custom_dir": "libraries/vectors/",
            "built_in_lucide": "2,500+ Lucide icons addressable as 'lucide:<name>' (e.g. 'lucide:compass')",
            "job_input": "Pass vector_assets: ['lucide:compass', 'my_icon.svg'] or [{name, color?}] into craft_animated_element or render_overlay(engine='artcraft').",
        },
    },
    "three_d_lane": {
        "guide": "GET /reels/api/3d/guide (MCP: get_3d_guide)",
        "endpoints": {
            "guide": "GET /reels/api/3d/guide",
            "assets": "GET/POST /reels/api/3d/assets",
            "validate": "POST /reels/api/3d/validate",
            "render": "POST /reels/api/3d/render",
        },
        "mcp_tools": ["get_3d_guide", "list_3d_assets", "register_3d_asset", "validate_3d_spec", "render_3d_scene"],
        "default_fps": 60,
        "styles": ["paper-collage-3d", "raw", "none"],
        "camera_presets": ["turntable", "orbit", "push-in", "cutaway-reveal"],
        "render_options": {
            "design_freedom": "Presets are optional overridable defaults. style='none' keeps GLB materials untouched, transparent background, neutral lighting, no outlines, and no grain/vignette.",
            "background": "mode (transparent|solid|gradient|newsprint|image_asset|hdri_asset), color, color_end, gradient_direction, texture_asset_id (library ID only), environment_strength, grain (default 0.0), vignette (default 0.0)",
            "ground": "enabled, mode (none|shadow_catcher|paper_plane|surface), color, offset_z, roughness, shadow_strength, shadow_softness, contact_shadow_strength",
            "materials": "keep_original (default true — never silently recolor), override_palette (default false), overrides[] per part/material name (base_color, roughness, metallic, emission_color/strength, opacity, texture_asset_id, repeat, offset, bump_strength)",
            "lighting": "preset (neutral|paper_collage_key|soft_archival|dramatic_side|flat_doc), key/fill/rim ({enabled, type: sun|point|spot|area, position, direction, intensity, color, shadow, shadow_softness}), ambient ({intensity, color}), environment_intensity",
            "ink_edges": "enabled (bool), thickness_px (0..20, default 2.0), color (#1A1816)",
            "post": "grain (0..1, default 0.0), vignette (0..1, default 0.0)",
            "camera": "preset, start_angle_deg, end_angle_deg, radius, distance_scale, height, target [x,y,z], focal_length_mm, fov_deg, easing (linear|ease_in_out|bezier), fit_margin",
            "validation": "Strict: unknown fields, out-of-range values, invalid hex colors, and unknown texture_asset_id values reject with INVALID_3D_SPEC naming the offending field.",
        },
        "engines": {
            "three": "Default fast path: Sculta .glb -> chrome_lane Three.js (60fps transparent ProRes 4444 .mov or VP9 .webm alpha overlay, no GPU VRAM lock).",
            "blender": "Hero opt-in path: Sculta .glb/.blend -> Blender 5.x headless (EEVEE default, CYCLES CUDA/OptiX opt-in), queued on existing 'gpu' lane holding gpu_vram_lock.",
        },
        "asset_library": "libraries/models/<slug>/{manifest.json, <slug>.glb, optional <slug>.sculta/.blend/preview.png} (legacy flat libraries/models/*.glb also supported); textures in libraries/textures/<id>/manifest.json.",
        "note": "Call get_3d_guide / GET /reels/api/3d/guide first for the Sculta-Pipe workflow, working example, paper-collage-3d RGB palette, structured background/ground/materials/lighting/ink_edges/camera options, and Blender error codes.",
    },
    "handwriting": {
        "description": "Unified deterministic handwriting renderer (v1) for all channels: exact Pillow+raqm shaped ink (Arabic ligatures, tashkeel, hamzat al-wasl) + fontTools glyph-outline pen paths (body before dots/diacritics) + voice-driven per-word reveal + calibrated hand asset with entry/exit fade. Transparent overlay outputs (VP9-alpha WebM, optional ProRes 4444 MOV, PNG sequence) are kept separate from composited MP4/contact-sheet previews.",
        "guide": "GET /reels/api/handwriting/guide (MCP: get_handwriting_guide)",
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
        "presets": {
            "taaraf": {"ink": "#B91C1C", "background": "#F7F1E4", "hand": True, "hand_tint": "warm"},
            "purificationjurney": {"ink": "#EAB308", "background": "#121820", "hand": True, "hand_tint": "none"},
            "purification": {"ink": "#EAB308", "background": "#121820", "hand": True, "hand_tint": "none"},
            "purification_green": {"ink": "#085440", "background": "#F7F1DE", "hand": True, "hand_tint": "none"},
            "doodle_twist": {"ink": "#1A1A1A", "background": "#FAF9F6", "hand": True, "hand_tint": "none"},
            "plain": {"ink": "#141414", "background": "transparent", "hand": False, "hand_tint": "none"},
        },
        "hand_tints": {
            "none": None,
            "warm": {"black": "#221B15", "white": "#F6F0E2"},
            "paper": {"black": "#2C241B", "white": "#EDE3CC"},
            "grey": {"black": "#141414", "white": "#F0F0F0"},
        },
        "hand_library": "libraries/handwriting/hands/<slug>/{manifest.json, <slug>.webp|.png}",
        "defaults": {"canvas": "1080x1920", "font_size": 105, "margin": 70, "fps": 30, "overlay_format": "prores"},
        "voice_rules": "Per-word timings from voice drive pen speed; simulated/auto timings are explicitly tagged timing_source='simulated'. When reel_id + align_from_reel_vo=true are passed, ASR supplies timings only and never replaces verified vocalized text.",
    },
    "montage": {
        "description": "Raw-takes multi-clip montage lane (/montage), strictly isolated from /reels and publishing (no publish route exists under /montage). Pipeline: upload takes -> analyze (Whisper speech bursts + silence detection) -> editable EDL -> dual-aspect 9:16 & 16:9 proxy render -> owner approval gate -> dual-aspect final render + SRT/VTT/ASS sidecars.",
        "ui": "/montage",
        "endpoints": {
            "list_jobs": "GET /montage/api/jobs",
            "create_job": "POST /montage/api/jobs",
            "get_job": "GET /montage/api/jobs/{job_id}",
            "get_status": "GET /montage/api/jobs/{job_id}/status",
            "upload_takes": "POST /montage/api/jobs/{job_id}/takes (multipart files)",
            "analyze": "POST /montage/api/jobs/{job_id}/analyze",
            "get_analysis": "GET /montage/api/jobs/{job_id}/analysis",
            "request_agent_specs": "POST /montage/api/jobs/{job_id}/request-agent-specs",
            "get_edl": "GET /montage/api/jobs/{job_id}/edl",
            "put_edl": "PUT /montage/api/jobs/{job_id}/edl",
            "render_proxy": "POST /montage/api/jobs/{job_id}/proxy",
            "approve_proxy": "POST /montage/api/jobs/{job_id}/approve (owner-only)",
            "render_final": "POST /montage/api/jobs/{job_id}/render (requires approved proxy for current edl_revision)",
            "review": "POST /montage/api/jobs/{job_id}/review (owner-only)",
            "files": "GET /montage/api/jobs/{job_id}/files/{rel_path}",
            "delete_job": "DELETE /montage/api/jobs/{job_id}",
        },
        "mcp_tools": [
            "montage_list_jobs",
            "montage_get_job",
            "montage_get_status",
            "montage_get_analysis",
            "montage_get_edl",
            "montage_update_edl",
            "montage_render_proxy",
            "montage_render_final",
        ],
        "auth_notes": "Scoped keys (rsk_...) need reels:montage:read (list/get/status/analysis/edl read), reels:montage:edl (EDL write), render:proxy (proxy render), render:final (final render). approve and review are strictly owner-only (__owner__) and intentionally not exposed as MCP tools.",
    },
    "bgm_library": {
        "endpoints": {
            "list": "GET /reels/api/bgm (MCP: list_bgm) — returns version, how_measured, rules, and tracks[] with kind (bed|sting), duration_s, level_dbfs, onsets_per_sec, brightness, end_level_pct, loopable, character, mood, licence, attribution; stings include measured t_hit, audible_start, audible_end, peak_dbfs, suggested_volume; beds include peak_window and quiet_window",
            "place_sting": "GET|POST /reels/api/bgm/place-sting (MCP: place_sting, CLI: place_sting.py) — computes a ready bgm_segments entry so a sting's measured t_hit lands on reveal_sec, trimming long builds via offset_sec",
            "preview_audio": "MCP: preview_bgm_audio — returns base64 MP3 sample (1..30s) so MCP-only agents can listen to tracks without HTTP access",
            "patch_metadata": "PATCH /reels/api/bgm/{file_name} (MCP: update_bgm_metadata) — update human-authored mood, notes, tags, licence, attribution",
            "upload": "POST /reels/api/bgm/upload — uploads and auto-measures track into catalog/bgm-catalog.json",
        },
        "sfx_library": {
            "list": "GET /reels/api/sfx (MCP: list_sfx) — lists all 10 bundled SFX (viedit/assets/sfx/) with measured duration_s, t_hit, audible_start, audible_end, level_dbfs, peak_dbfs, brightness, and download url",
            "download": "GET /reels/sfx/{file_name} — downloads raw WAV (accepts 'whoosh-in' or 'whoosh-in.wav')",
        },
        "bgm_track": "Single full-reel bed filename on create_reel / update_reel / PUT /reels/api/{reel_id}. Strictly validated: only kind='bed' tracks are accepted (400 on sting, list, or unknown filename); empty string '' clears BGM.",
        "bgm_segments": {
            "field": "bgm_segments[] on update_reel / PUT /reels/api/{reel_id}",
            "schema": "{track, start_sec, end_sec, offset_sec?, fade_in_sec?, fade_out_sec?, volume? | volume_db?}",
            "behavior": "Mixes multiple beds and timed kind='sting' tracks into work/brolls/vo_bgm.wav via FFmpeg (atrim, afade, volume, adelay, amix), overriding single bgm_track when non-empty.",
        },
        "duckDuringSpeech": "audioTrack.duckDuringSpeech is a global boolean for the single-track fallback (bgm_track); when bgm_segments is non-empty, segments are pre-mixed into work/brolls/vo_bgm.wav using each segment's volume/fade curves and duckDuringSpeech does not apply per-segment (set segment volume directly, e.g. 0.15-0.25 under VO).",
    },
    "motion_lane": {
        "description": "Full-reel deterministic HTML/CSS/SVG Playwright -> FFmpeg motion-graphic renderer reusing existing VO, Whisper ASR word-sync (-0.08s..-0.15s visual-leads-voice), BGM/bgm_segments, bundled SFX auto-mapped via measured t_hit, lock, and publishing (bypasses Flow B-roll generation).",
        "gsap_version": "3.15.1",
        "gsap_bundle": "motion_lane/vendor/gsap.min.js (/vendor/gsap.min.js, no CDN)",
        "caption_modes": ["phrase", "word", "word_lit", "none"],
        "auto_sfx": "plan.auto_sfx (default false since 4.5): when true, beats get bundled SFX auto-mapped per style (whoosh-in, pop, paper-turn, shimmer…) aligned via list_sfx t_hit; explicit plan.sfx[] always plays.",
        "built_in_styles": ["evidence-board", "glass-ui", "neon-glow", "editorial-cutout", "custom"],
        "endpoints": {
            "list_styles": "GET /reels/api/motion/styles (MCP: list_motion_styles) — lists the 4 built-in styles, custom templates, and motion_plan.json schema",
            "save_plan": "POST /reels/api/{reel_id}/motion-plan (MCP: save_motion_plan) — validates, Whisper-ASR-aligns, and saves motion_plan.json (sets render_lane='motion')",
            "get_plan": "GET /reels/api/{reel_id}/motion-plan (MCP: get_motion_plan) — returns saved motion_plan.json",
            "dependency_index": "MCP: get_library_dependency_index — scans saved motion_plan.json & edit_plan.json across reels",
            "preview_stills": "POST /reels/api/{reel_id}/motion-preview (MCP: preview_motion_stills) — renders fast preview PNG stills + tiled contact_sheet.png",
            "render": "POST /reels/api/{reel_id}/render (MCP: render_reel) — automatically routes to motion_lane when motion_plan.json is active",
            "custom_templates": "GET|POST /reels/api/motion/templates, DELETE /reels/api/motion/templates/{template_id} (MCP: list_custom_motion_templates, register_custom_motion_template, delete_custom_motion_template) — submit reusable HTML/CSS/JS beat templates with auto-rendered Playwright PNG preview (/static/templates/motion_<id>.png)",
        },
    },
    "gpu_preprocessing": {
        "lane": "gpu (serialized VRAM lock coordinated with CUDA Whisper)",
        "endpoints": {
            "parallax": "POST /reels/api/{reel_id}/preprocess/parallax (MCP: preprocess_reel_parallax — Depth Anything V2 + BiRefNet + LaMa -> 2.5D NVENC parallax clip)",
            "cutout": "POST /reels/api/{reel_id}/preprocess/cutout (MCP: preprocess_reel_cutout — BiRefNet RGBA cutout + LaMa background inpainting)",
            "interpolate": "POST /reels/api/{reel_id}/preprocess/interpolate (MCP: interpolate_reel_video — RIFE/MCI 30/60fps clip smoothing)",
        },
        "post_grade": {
            "edit_plan_field": "postGrade",
            "engine": "FFmpeg libplacebo (Vulkan) with automatic CPU fallback + built-in xfade transitions",
            "options": ["lutPath", "shaderPath", "paperGrain", "chromaticAberration", "contrast", "saturation", "brightness"],
        },
        "runtime": gpu_preprocess.get_gpu_capabilities(),
    },
    "unified_visual_identity": flow_media.UNIFIED_VISUAL_IDENTITY,
    "visual_aspect_policy": {
        "default_format": "reel",
        "catalog_default_aspect": "9:16",
        "reel": {
            "format": "reel",
            "aspect": "9:16",
            "width": 1080,
            "height": 1920,
            "allowed_snippet_aspects": ["vertical", "responsive"],
            "rejected_snippet_reason_code": "WIDE_SNIPPET_IN_VERTICAL",
            "stage_mode": "fullscreen",
        },
        "long": {
            "format": "long",
            "aspect": "16:9",
            "width": 1920,
            "height": 1080,
            "allowed_snippet_aspects": ["wide", "responsive"],
            "rejected_snippet_reason_code": "VERTICAL_SNIPPET_IN_WIDE",
            "stage_mode": "fullscreen",
        },
        "enforcement": [
            "POST /reels/api/{reel_id}/edit-plan and MCP upload_edit_plan reject opposite-aspect snippets (409).",
            "POST /reels/api/{reel_id}/render runs review first; snippet_aspect fails with WIDE_SNIPPET_IN_VERTICAL or VERTICAL_SNIPPET_IN_WIDE.",
            "viedit render hard-fails opposite-aspect snippets even with review:'skip' or force:true.",
            "Catalog search/recipes default to aspect='9:16'; pass aspect='16:9' for long videos.",
        ],
    },
    "mcp_image_upload": {
        "tools": ["upload_reel_cover"],
        "input": "image_base64 (raw base64 or data:image/...;base64,...)",
        "formats": ["image/jpeg", "image/png", "image/webp"],
        "max_mb": MAX_IMAGE_UPLOAD_MB,
        "max_mb_env": "REELS_MAX_IMAGE_UPLOAD_MB",
        "rest_equivalent": "POST /reels/api/{reel_id}/upload with kind=cover",
    },
    "snippet_catalog_endpoints": {
        "total_snippets": snippet_catalog.get_categories_summary().get("total_snippets", 52),
        "libraries": snippet_catalog.get_categories_summary().get("libraries", {}),
        "drawing_guidance": snippet_catalog.DRAWING_GUIDANCE,
        "browse_categories": "GET /reels/api/catalog/categories (MCP: browse_snippet_catalog)",
        "semantic_search": "GET /reels/api/catalog/search?q=<arabic_or_english>&narrative_role=<role>&aspect=9:16|16:9&library=&category= (MCP: search_snippets; defaults to aspect=9:16 for reels)",
        "get_recipe": "GET /reels/api/catalog/snippets/{snippet_ids}?theme=flow-images|flow-videos&aspect=9:16|16:9 (MCP: get_snippet_recipe; defaults to aspect=9:16)",
        "list_custom": "GET /reels/api/catalog/custom (MCP: list_custom_snippets — list all custom agent-registered presets)",
        "register_custom": "POST /reels/api/catalog/custom (MCP: register_custom_snippet — save reusable skia-canvas-draw presets + auto PNG preview)",
        "delete_custom": "DELETE /reels/api/catalog/custom/{snippet_id} (MCP: delete_custom_snippet)",
        "aspect_rule": "Reels are 9:16 and accept only 1080x1920-native or responsive snippets; long videos are 16:9 and accept only 1920x1080-native or responsive snippets. Policies are enforced at edit-plan upload, review, and viedit render (WIDE_SNIPPET_IN_VERTICAL / VERTICAL_SNIPPET_IN_WIDE).",
        "inspect_audio_timing": "GET /reels/api/{reel_id}/audio-timing (MCP: inspect_reel_audio)",
        "transcribe_audio": "POST /reels/api/{reel_id}/transcribe (MCP: transcribe_reel_audio — local CUDA whisper-large-v3-turbo)",
        "ui_catalog": "/reels/catalog",
    },
    "flow_json_prompts": {
        "supported": True,
        "schemas": ["A: typography_and_layout", "B: coordinate_system + elements[]"],
        "coordinate_system": {"origin": "top_left", "range": "0.0_to_1.0",
                              "box_format": "center_x, center_y, width, height"},
        "guide": "/reels/api/flow-json/guide (MCP: get_flow_json_prompt_guide)",
        "validate": "/reels/api/flow-json/validate (MCP: validate_flow_json_prompt)",
        "build": "/reels/api/flow-json/build (MCP: build_flow_json_prompt)",
        "skill": "skills/flow-json-prompts/SKILL.md",
        "bands_fraction": {"title": [0.0, 0.135417], "art": [0.135417, 0.755208],
                           "caption": [0.755208, 0.9375], "margin": [0.9375, 1.0]},
        "rule": "baked text must sit inside title, caption or margin; caption-band text is flagged because the renderer draws VO captions there",
    },
    "recommended_workflow": [
        "1. Inspect GET /reels/api/capabilities and GET /reels/api/{reel_id}. When creating a new reel (POST /reels/api/create or MCP create_reel), always pass your agent/client name in 'editor' (or X-Reel-Editor HTTP header).",
        "2. Inspect actual speech timing of vo.wav / vo_bgm.wav (silencedetect or ASR) so captions and scenes match spoken words.",
        "3. Design the plan: GET /reels/api/{reel_id}/brief (MCP get_reel_brief) returns script, VO speech phrases, recommended scene windows, bands/limits and per-code hints. Author edit_plan.json, then POST /reels/api/{reel_id}/plan/validate (MCP validate_reel_plan) until ok=true, then save with POST /reels/api/{reel_id}/edit-plan (MCP upload_edit_plan). POST /reels/api/{reel_id}/auto-plan (MCP build_reel_plan) is only a timings scaffold. Use aspect=9:16 for reels or aspect=16:9 for long videos in catalog/recipe calls.",
        "4. Optional: refine the plan and upload it via POST /reels/api/{reel_id}/edit-plan (JSON body or multipart file).",
        "5. Run POST /reels/api/{reel_id}/review (or MCP review_reel) and apply the modification plan.",
        "6. Trigger render via POST /reels/api/{reel_id}/render (review runs first; 409 + review if needs_changes) and poll GET /reels/api/{reel_id}. auto_plan is false by default: if no plan exists the API returns 400 with design guidance; pass {\"auto_plan\": true} only to accept the heuristic scaffold.",
    ],
    "aspect_presets": {
        "9:16": {"width": 1080, "height": 1920, "use": "Reels / Shorts / TikTok"},
        "16:9": {"width": 1920, "height": 1080, "use": "YouTube Long Videos"},
        "4:5": {"width": 1080, "height": 1350, "use": "Instagram Feed"},
        "1:1": {"width": 1080, "height": 1080, "use": "Square Social"},
    },
    "fonts": [
        {"id": "lalezar", "family": "Lalezar", "best_for": "All captions, titles, snippet labels (bundled face, no fallbacks)"},
    ],
    "caption_presets": ["word-pill"],
    "caption_animations": ["pop"],
    "motion_snippets": [
        {"template": "editorial-cover", "category": "Editorial", "fields": ["kicker", "metric", "title", "subtitle"], "description": "Newspaper/magazine masthead cover with animated rules."},
        {"template": "chapter-title", "category": "Editorial", "fields": ["kicker", "title", "subtitle"], "description": "Section divider with kicker badge and expanding rule."},
        {"template": "quote-highlight", "category": "Editorial", "fields": ["title", "highlightText", "subtitle"], "description": "Quote card with animated chisel marker sweep inline over highlightText when it appears in title, or as a swept callout row below when distinct."},
        {"template": "lower-third", "category": "Editorial", "fields": ["title", "subtitle"], "description": "Accent-bordered speaker/source lower-third bar."},
        {"template": "subscribe-cta", "category": "CTA", "fields": ["title", "subtitle", "handle"], "description": "Spring-animated pulsing call-to-action pill."},
        {"template": "stat-counter", "category": "Data Viz", "fields": ["kicker", "title", "subtitle", "values[0]", "metric"], "description": "easeOutExpo numeric counter with circular SVG ring."},
        {"template": "donut-chart", "category": "Data Viz", "fields": ["kicker", "title", "values[0]", "metric"], "description": "Animated SVG ring percentage chart."},
        {"template": "bar-chart", "category": "Data Viz", "fields": ["kicker", "title", "items[]", "values[]", "metric"], "description": "Staggered vertical bar chart with live labels."},
        {"template": "comparison-chart", "category": "Data Viz", "fields": ["kicker", "title", "items[2]", "values[2]", "metric"], "description": "Side-by-side 2-card comparison with progress bars."},
        {"template": "funnel-chart", "category": "Data Viz", "fields": ["kicker", "title", "items[]", "values[]", "metric"], "description": "Stepped conversion/drop-off funnel bars."},
        {"template": "bullet-chart", "category": "Data Viz", "fields": ["kicker", "title", "items[]", "values[]", "metric"], "description": "Metric bars measured against a vertical target marker."},
        {"template": "progress-steps", "category": "Sequence", "fields": ["kicker", "title", "items[]"], "description": "Numbered sequential action cards sliding in with stagger."},
        {"template": "timeline-era", "category": "Sequence", "fields": ["kicker", "title", "items[] ('Year | Event')"], "description": "Vertical milestone timeline with growing track."},
        {"template": "explainer-flow", "category": "Sequence", "fields": ["kicker", "title", "items[] (max 4)"], "description": "Cause-and-effect node flow diagram with directional arrows."},
        {"template": "grid-bg", "category": "Backdrop", "fields": ["title", "theme"], "description": "Animated parchment/dark parallax grid backdrop."},
        {"template": "bokeh-bg", "category": "Backdrop", "fields": ["theme"], "description": "Deterministic seeded-random floating bokeh backdrop."},
    ],
    "motion_overlay_common_options": {
        "layer": ["background", "between-bg-and-fg", "below-captions", "above-captions"],
        "placement": ["top", "center", "bottom", "fullscreen"],
        "blendMode": ["source-over", "screen", "multiply", "overlay", "soft-light", "lighter", "color-burn"],
        "enterAnim": ["fade", "pop-spring", "slide-up", "slide-down", "slide-rtl", "slide-ltr", "wipe-rtl", "stamp-slam", "blur-in", "none"],
        "exitAnim": ["fade", "pop-spring", "slide-up", "slide-down", "slide-rtl", "slide-ltr", "wipe-rtl", "stamp-slam", "blur-in", "none"],
        "enterSec": "0.05..2.0 (override entrance duration)",
        "exitSec": "0.05..2.0 (override exit duration)",
        "opacity": "0..1 (honored on snippets[] and brolls[])",
        "theme": ["editorial", "dark", "custom"],
        "transparent": "boolean (true to overlay over brolls/video, false for full parchment/dark card)",
        "rtl": "boolean (default true)",
        "font": "lalezar ONLY (bundled face, no fallbacks)",
        "custom_colors": ["bgColor", "accentColor", "inkColor"],
    },
    "ken_burns": {
        "field": "brolls[].kenBurns",
        "modes": ["none", "zoom-in", "zoom-out", "pan-left", "pan-right", "pan-up", "pan-down", "zoom-pan-diag", "dramatic-push"],
        "extra_fields": {
            "kenBurnsIntensity": "0..2 (default 1.0)",
            "focusX": "0..1 normalized horizontal focal anchor (default 0.5)",
            "focusY": "0..1 normalized vertical focal anchor (default 0.45)",
        },
        "tip": "Alternate across consecutive still scenes (e.g. zoom-in -> pan-right -> zoom-out -> pan-left -> zoom-pan-diag) so every shot has distinct motion.",
    },
    "broll_transitions": {
        "plan_default_field": "brollTransition: { type, durationSec }",
        "per_broll_field": "brolls[].transition: { type, durationSec }",
        "duration_range_sec": [0.08, 2.0],
        "types": [
            "none", "fade", "crossfade", "ink-wash",
            "whip-pan-left", "whip-pan-right", "whip-pan-up", "whip-pan-down",
            "zoom-through", "light-leak-flash", "paper-tear", "iris-focus",
        ],
        "recommended_documentary": ["ink-wash", "paper-tear", "light-leak-flash", "crossfade", "iris-focus"],
    },
    "camera_and_depth": {
        "cameraMotion": ["none", "slow-zoom-in", "slow-zoom-out", "punch-in", "ken-burns", "handheld", "impact-shake"],
        "cameraMotion_scope": "Top-level plan.cameraMotion or per-shot brolls[].cameraMotion",
        "cameraImpacts": "Array of { atSec, type: 'punch'|'shake'|'flash'|'zoom-pulse', intensity: 0.05..2.0, durationSec: 0.08..2.0 } for dramatic reveals & thumps",
        "backgroundFocusBlur": "boolean | { enabled: true, maxBlurPx: 0..24 (default 6) } — gently blurs background plate while foreground snippets are active",
        "depth_sandwiching_2_5d": {
            "how": "1) Run preprocess_reel_cutout (BiRefNet + LaMa) -> produces fg cutout PNG. 2) Set brolls[].fgCutoutAsset + optional fgParallaxScale (default 1.04). 3) Place Arabic titles, stats, or Chrome overlays on layer: 'between-bg-and-fg' so they render BEHIND the hero subject.",
        },
    },
    "color_and_video_effects": {
        "colorPresets": [
            "none", "clean", "warm", "cinematic", "crisp", "bw", "vibrant", "moody",
            "teal-orange", "vintage", "parchment-warm", "cinematic-sepia", "ancient-gold",
            "indigo-mystery", "film-print",
        ],
        "videoEffects": [
            "none", "chromatic-aberration", "zoom-blur", "lens-blur", "fisheye",
            "duotone", "thermal-vision", "pixelate", "crt-glitch",
        ],
        "postGrade": {
            "fields": ["enabled", "lutPath", "shaderPath", "paperGrain (0..1)", "chromaticAberration (0..10)", "contrast (0.5..2.0)", "saturation (0..2.5)", "brightness (-0.5..0.5)"],
            "note": "Combines cleanly with colorPreset and videoEffect in the FFmpeg output filter chain.",
        },
    },
    "retention_finishing": {
        "progressBar": "{ enabled: true, position: 'top'|'bottom', color: '#D97706', trackColor: 'rgba(255,255,255,0.16)', heightPx: 2..24, rtl: true, chapterTicks: [0.25, 0.5, 0.75], glow: true }",
        "brandBadge": "{ text: '@taaraf.eg', subtext?: 'تعرف', position: 'top-left'|'top-right'|'bottom-left'|'bottom-right', accentColor: '#F59E0B' }",
        "caption_word_pill": "Set captionStyle.preset='word-pill' and optional captionStyle.pillColor (e.g. 'rgba(217, 119, 6, 0.34)') for a subtle brushstroke pill behind the currently spoken word.",
        "autoSfx": "{ hookIn?: 'whoosh-in', brollIn?: 'paper-turn', transition?: 'paper-turn', snippetIn?: 'pop', hookOut?: 'shimmer', volume: 0.35 }",
    },
    "sfx_bundled": ["paper-turn", "paper-rustle", "whoosh-in", "whoosh-out", "pop", "shimmer", "tick", "thump", "ding", "swoosh-soft"],
    "visual_effects": {
        "vignette": {"enabled": "boolean", "amount": "0..1 (alias: strength)", "radius": "0..1 (default 0.62)", "color": "hex (auto sepia #2A1A0E on parchment)"},
        "filmGrain": {"enabled": "boolean", "amount": "0..1 (cached seamless organic grain tile)"},
        "lightLeak": {"enabled": "boolean", "seed": "number", "hueShift": "0..360", "opacity": "0..1", "atSec": "number", "durationSec": "number"},
        "scanlines": {"enabled": "boolean", "opacity": "0..1"},
        "paperTexture": {"enabled": "boolean", "opacity": "0..1 (default 0.14)"},
        "lensStreak": {"enabled": "boolean", "opacity": "0..1", "color": "hex (default #FDE68A)", "atSec": "optional number", "durationSec": "number"},
        "vignettePulse": {"enabled": "boolean", "bpm": "30..220", "amount": "0..1", "color": "hex"},
        "atmosphericHaze": {"enabled": "boolean", "opacity": "0..1 (default 0.24)", "color": "hex (default #F5E6CC)", "speed": "0.1..3"},
        "waterCaustics": {"enabled": "boolean", "opacity": "0..1 (default 0.20)", "color": "hex (default #BAE6FD)", "speed": "0.1..3"},
        "warmHalation": {"enabled": "boolean", "opacity": "0..1 (default 0.22)", "color": "hex (default #EA580C)"},
        "audioPulse": {"enabled": "boolean", "amount": "0..1 (default 0.24)", "color": "hex (default #F59E0B)", "mode": "vignette | glow | border (driven by real VO RMS envelope)"},
        "particles": ["none", "snow", "rain", "starburst", "dust", "embers"],
    },
    "finishing_presets": {
        "parchment-documentary": {
            "description": "Signature Taaraf aged-parchment documentary look with ink-wash transitions, warm sepia vignette, floating dust, RTL golden progress thread, and auto paper-turn SFX.",
            "colorPreset": "parchment-warm",
            "brollTransition": {"type": "ink-wash", "durationSec": 0.45},
            "cameraMotion": "handheld",
            "visualEffects": {
                "vignette": {"enabled": True, "amount": 0.24, "color": "#2A1A0E"},
                "filmGrain": {"enabled": True, "amount": 0.06},
                "warmHalation": {"enabled": True, "opacity": 0.16, "color": "#EA580C"},
                "particles": "dust",
            },
            "progressBar": {"enabled": True, "position": "top", "color": "#D97706", "trackColor": "rgba(42,26,14,0.18)", "heightPx": 6, "rtl": True, "glow": True},
            "autoSfx": {"hookIn": "whoosh-in", "transition": "paper-turn", "snippetIn": "pop", "volume": 0.34},
            "suggested_chrome_overlays": ["pixi-god-rays", "three-compass-rose", "pixi-old-film"],
        },
        "mystery-dramatic": {
            "description": "High-tension historical mystery with embers, indigo grading, light-leak cuts, audio-reactive glow, and dramatic thump impacts.",
            "colorPreset": "indigo-mystery",
            "brollTransition": {"type": "light-leak-flash", "durationSec": 0.4},
            "cameraMotion": "handheld",
            "visualEffects": {
                "vignette": {"enabled": True, "amount": 0.36, "color": "#120B08"},
                "filmGrain": {"enabled": True, "amount": 0.08},
                "audioPulse": {"enabled": True, "amount": 0.22, "color": "#F59E0B", "mode": "vignette"},
                "particles": "embers",
            },
            "progressBar": {"enabled": True, "position": "top", "color": "#F97316", "trackColor": "rgba(255,255,255,0.16)", "heightPx": 6, "rtl": True, "glow": True},
            "autoSfx": {"hookIn": "thump", "transition": "whoosh-in", "snippetIn": "shimmer", "volume": 0.36},
            "suggested_chrome_overlays": ["pixi-ember-burst", "ogl-ink-wipe", "pixi-ink-bleed"],
        },
        "ancient-sea": {
            "description": "Aquatic / Nile / fossil-ocean stories with shimmering water caustics, atmospheric haze, and smooth crossfade dissolves.",
            "colorPreset": "cinematic",
            "brollTransition": {"type": "crossfade", "durationSec": 0.5},
            "cameraMotion": "handheld",
            "visualEffects": {
                "vignette": {"enabled": True, "amount": 0.26, "color": "#0C1E2E"},
                "waterCaustics": {"enabled": True, "opacity": 0.2, "color": "#BAE6FD", "speed": 0.9},
                "atmosphericHaze": {"enabled": True, "opacity": 0.18, "color": "#E0F2FE", "speed": 0.6},
                "particles": "dust",
            },
            "progressBar": {"enabled": True, "position": "top", "color": "#38BDF8", "trackColor": "rgba(255,255,255,0.16)", "heightPx": 6, "rtl": True, "glow": True},
            "autoSfx": {"hookIn": "swoosh-soft", "transition": "swoosh-soft", "snippetIn": "shimmer", "volume": 0.32},
            "suggested_chrome_overlays": ["pixi-water-caustics", "pixi-god-rays"],
        },
        "desert-epic": {
            "description": "Sun-drenched Egyptian desert & temples with ancient-gold grading, warm halation, paper-tear wipes, and sand particles.",
            "colorPreset": "ancient-gold",
            "brollTransition": {"type": "paper-tear", "durationSec": 0.45},
            "cameraMotion": "handheld",
            "visualEffects": {
                "vignette": {"enabled": True, "amount": 0.24, "color": "#2A1A0E"},
                "warmHalation": {"enabled": True, "opacity": 0.24, "color": "#EA580C"},
                "filmGrain": {"enabled": True, "amount": 0.06},
                "particles": "dust",
            },
            "progressBar": {"enabled": True, "position": "top", "color": "#F59E0B", "trackColor": "rgba(42,26,14,0.18)", "heightPx": 6, "rtl": True, "glow": True},
            "autoSfx": {"hookIn": "whoosh-in", "transition": "paper-turn", "snippetIn": "ding", "volume": 0.34},
            "suggested_chrome_overlays": ["ogl-heat-shimmer", "particles-sand", "pixi-god-rays", "three-artifact-spin"],
        },
        "clean-minimal": {
            "description": "Crisp modern explainer with subtle film print grade, iris-focus transitions, and minimal distraction.",
            "colorPreset": "film-print",
            "brollTransition": {"type": "iris-focus", "durationSec": 0.4},
            "cameraMotion": "none",
            "visualEffects": {
                "vignette": {"enabled": True, "amount": 0.16, "color": "#1E140A"},
                "filmGrain": {"enabled": True, "amount": 0.03},
                "particles": "none",
            },
            "progressBar": {"enabled": True, "position": "top", "color": "#FACC15", "trackColor": "rgba(255,255,255,0.16)", "heightPx": 5, "rtl": True, "glow": False},
            "autoSfx": {"hookIn": "pop", "transition": "swoosh-soft", "volume": 0.3},
            "suggested_chrome_overlays": ["lottie-accent"],
        },
    },
    "edit_plan_endpoints": {
        "get_plan": "GET /reels/api/{reel_id}/edit-plan",
        "brief": "GET /reels/api/{reel_id}/brief (MCP: get_reel_brief — script, VO beats, windows, constraints, plan/review state, reason-code hints in one call)",
        "validate_plan": "POST /reels/api/{reel_id}/plan/validate (MCP: validate_reel_plan — validates a candidate plan with zero side effects; returns failures[] with hint plus non-blocking pending_assets[])",
        "upload_or_update_plan": "POST /reels/api/{reel_id}/edit-plan (accepts JSON body or multipart file)",
        "plan_versions": "work/plans/plan_vN.json (previous plan archived on every save)",
        "auto_plan_scaffold": "POST /reels/api/{reel_id}/auto-plan (MCP: build_reel_plan — timings scaffold only, NOT the creative path)",
        "trigger_render": "POST /reels/api/{reel_id}/render (body: {review: require|skip, force: bool, auto_plan: bool}). auto_plan defaults to false: a missing plan returns 400 with design guidance instead of silently scaffolding.",
    },
    "pre_render_review": {
        "rest": "POST/GET /reels/api/{reel_id}/review",
        "mcp_tool": "review_reel",
        "mode": "deterministic (0 tokens; external agent handles qualitative review)",
        "render_gate": "POST /reels/api/{reel_id}/render defaults to review=require; needs_changes -> 409 + review; force=true overrides",
        "artifacts": "data/reels/{reel_id}/review.json (0600)",
        "checks": ["metadata", "assets", "edit_plan", "captions", "audio", "video", "cover", "publishing"],
    },
    "flow_media": {
        "generate_cover": "POST /reels/api/{reel_id}/generate-cover (Google Flow over CDP 9223 -> unified cover.jpg for both thumb & post; requires Flow JSON with large Arabic title + smaller Arabic description)",
    },
}


# Same word-pill/pop style with spoken-word highlighting; lalezar only (bundled font).
POP_CAPTION_STYLE = {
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

CAPTION_FONT_VARIANTS = [
    {
        "id": "lalezar_pop",
        "name": "Lalezar · Pop (Spoken Highlight)",
        "desc": "Pop Captions with Lalezar font highlighting spoken words in real time.",
        "best_for": "Hooks, high-impact facts, social (flow-images & flow-videos)",
        "captionStyle": {**POP_CAPTION_STYLE, "font": "lalezar"},
    },
]

CAPTION_TEMPLATES = list(CAPTION_FONT_VARIANTS)

COVER_PROMPT_TEMPLATES = [
    {
        "id": "vintage-parchment",
        "name": "Vintage Illustration on Parchment (9:16 · flow-images)",
        "kind": "cover",
        "aspect_ratio": "9:16",
        "recommended_template": "flow-images",
        "desc": "رسمة توضيحية كاملة الكادر بالألوان والحبر على ورق البردي الدافئ (#EADBC0) بدون إطار خارجي أو كارت، مع ظلال 2.5D.",
        "prompt_template": (
            "Full-bleed vertical 9:16 editorial illustration drawn in rich colored ink and watercolor on warm aged parchment paper (#EADBC0), "
            "edge-to-edge composition with no outer border, no decorative frame, and no tarot-card styling, with subtle layered paper-cut 2.5D drop shadows. "
            "In the center, a symbolic, vivid colored editorial illustration representing: {title}. "
            "Clean upper Arabic title \"{hook_line1}\" in bold dark ink Arabic letters (#1F1812) with subtle terracotta and gold outline (optional subtle callout box around text only if needed for legibility), "
            "and a clean second line \"{hook_line2}\". Hand-drawn archival engraving texture, crisp focus, high contrast, no outer border, no card frame, no watermark."
        ),
    },
    {
        "id": "editorial-post-9x16",
        "name": "Editorial Parchment Post (9:16 · Reel Teaser)",
        "kind": "post",
        "aspect_ratio": "9:16",
        "recommended_template": "flow-images",
        "desc": "بوست تشويقي رأسي 9:16 كامل الكادر بدون إطار خارجي على ورق البردي (#EADBC0) للريلز والشورتس.",
        "prompt_template": (
            "Full-bleed vertical 9:16 editorial illustration drawn in rich colored ink and watercolor on warm aged parchment paper (#EADBC0), "
            "edge-to-edge composition with no outer border, no card frame, and soft 2.5D paper-cut drop shadows depicting: {title}. "
            "Bold Arabic headline in the upper third: \"{hook_line1}\" in crisp dark ink with warm gold glow, and a smaller second line: \"{hook_line2}\". "
            "Render both Arabic lines in the exact same style without tashkeel (both lines without diacritics/vocalisation); "
            "no outer borders, no tarot-card styling, no empty decorative banners, ribbons, or blank plaques. High contrast, archival paper grain, no watermark, no clutter."
        ),
    },
    {
        "id": "editorial-post-16x9",
        "name": "Editorial Parchment Post (16:9 · Teaser)",
        "kind": "post",
        "aspect_ratio": "16:9",
        "recommended_template": "flow-images",
        "desc": "بوست تشويقي أفقي 16:9 كامل الكادر بدون إطار خارجي على ورق البردي (#EADBC0).",
        "prompt_template": (
            "Full-bleed landscape 16:9 editorial diptych illustration drawn in rich colored ink and watercolor on warm aged parchment paper (#EADBC0), "
            "edge-to-edge composition with no outer border, no card frame, and soft 2.5D paper-cut drop shadows depicting: {title}. "
            "Bold Arabic headline on the left: \"{hook_line1}\" in crisp dark ink with warm gold glow, and a smaller second line: \"{hook_line2}\". "
            "Render both Arabic lines in the exact same style without tashkeel (both lines without diacritics/vocalisation); "
            "no outer borders, no tarot-card styling, no empty decorative banners, ribbons, or blank plaques. High contrast, archival paper grain, no watermark, no clutter."
        ),
    },
    {
        "id": "macro-crystal-parchment",
        "name": "Macro Realistic Full-Bleed (9:16)",
        "kind": "cover",
        "aspect_ratio": "9:16",
        "recommended_template": "flow-images",
        "desc": "لقطة ماكرو واقعية عالية التباين كاملة الكادر بدون إطار خارجي مع نص عربي عريض في الثلث العلوي.",
        "prompt_template": (
            "Full-bleed vertical 9:16 documentary thumbnail with no outer border and no card frame. "
            "Dramatic macro photograph representing {title}, moody natural lighting, crisp specular highlights and depth. "
            "Large bold Arabic text in the upper third: \"{hook_line1}\" in thick white letters with a dark outline, and a smaller second line below: \"{hook_line2}\". "
            "High contrast, no outer border, no watermark, no clutter."
        ),
    },
    {
        "id": "dramatic-period-poster",
        "name": "Dramatic Period Illustration (9:16)",
        "kind": "cover",
        "aspect_ratio": "9:16",
        "recommended_template": "flow-videos",
        "desc": "رسم تاريخي/وثائقي درامي بإضاءة جانبية قوية وتدرج ذهبي.",
        "prompt_template": (
            "Vertical 9:16 hyper-realistic period documentary illustration depicting {title}, desaturated sepia-and-teal cinematic grade, dramatic rim light, atmospheric depth. "
            "Large bold Arabic hook text at the top: \"{hook_line1}\" in thick golden-white letters with dark shadow, and second line: \"{hook_line2}\". "
            "No watermark."
        ),
    },
    {
        "id": "minimal-editorial-diagram",
        "name": "Colored Ink Diagram on Paper (9:16 / 16:9)",
        "kind": "both",
        "aspect_ratio": "9:16",
        "recommended_template": "flow-images",
        "desc": "رسم توضيحي علمي ملون بالحبر وألوان مائية على ورق البردي مع ظلال خفيفة.",
        "prompt_template": (
            "Editorial colored ink and watercolor scientific illustration on warm textured parchment paper (#EADBC0) with soft 2.5D paper-cut shadows explaining {title}. "
            "Clean terracotta (#8B3A2B) and ocean blue (#2A5775) accents, bold Arabic title \"{hook_line1}\" and subtitle \"{hook_line2}\" at the top. "
            "Crisp, uncluttered, no watermark."
        ),
    },
]


ART_STYLES = {
    "dramatic-period": "hyper-realistic period illustration, desaturated sepia-and-brown cinematic grade, strong rim light, high contrast, atmospheric depth",
    "cinematic-realistic": "photorealistic 35mm documentary photography, natural textures, dramatic volumetric lighting, shallow depth of field",
    "ink-sketch": "hand-drawn ink and charcoal editorial sketch on warm textured paper, fine cross-hatching, classic illustration",
    "vintage-painting": "classic museum oil painting style, rich visible brushstrokes, dramatic chiaroscuro lighting",
    "stylized-3d": "stylized 3D cinematic render, soft studio rim light, rich textures, atmospheric lighting",
    "minimal-editorial": "clean flat 2D editorial vector illustration, muted earthy tones, crisp dark ink outlines",
}


@router.get("/reels/api/templates")
async def api_list_templates():
    return {
        "templates": TEMPLATES_CATALOG,
        "caption_templates": CAPTION_TEMPLATES,
        "caption_font_variants": CAPTION_FONT_VARIANTS,
        "cover_prompt_templates": COVER_PROMPT_TEMPLATES,
    }


@router.get("/reels/api/capabilities")
async def api_server_capabilities(channel_id: Optional[str] = None, include_archived: bool = False):
    import channels as _ch
    import reels_routes as _rr
    os.makedirs(_rr.BGM_DIR, exist_ok=True)
    bgm = sorted([f for f in os.listdir(_rr.BGM_DIR) if f.lower().endswith((".mp3", ".wav", ".m4a", ".ogg"))])
    ch_list = [
        {
            "channel_id": c["channel_id"],
            "display_name": c["display_name"],
            "language": c["language"],
            "rtl": c["rtl"],
            "enabled_platforms": c["enabled_platforms"],
        }
        for c in _ch.list_channels()
    ]
    selected_ch = None
    if channel_id and str(channel_id).strip():
        try:
            selected_ch = _ch.get_channel(channel_id)
        except _ch.ChannelError:
            selected_ch = None
    out = {
        **SERVER_CAPABILITIES,
        "channel_isolation": {
            "required_on_create": True,
            "header_fallback": "X-Reel-Channel",
            "default_legacy_channel": _ch.DEFAULT_CHANNEL_ID,
            "list_tool": "list_channels",
            "platform_toggles_enforced": True,
            "brand_leak_gate": "CROSS_CHANNEL_BRAND_LEAK",
        },
        "channels": ch_list,
        "art_styles": ART_STYLES,
        "bgm_tracks": bgm,
        "installed_fonts": _rr._list_fonts_catalog(),
        "caption_templates": CAPTION_TEMPLATES,
        "caption_font_variants": CAPTION_FONT_VARIANTS,
        "cover_prompt_templates": COVER_PROMPT_TEMPLATES,
        "templates_and_snippets": TEMPLATES_CATALOG,
    }
    if selected_ch:
        out["active_channel"] = selected_ch
    import snippet_catalog as _sc
    ov = _sc.load_library_overrides()
    ec_ov = ov.get("effectcraft_template") or {}
    ch_ov = ov.get("chrome_overlay") or {}
    mb_ov = ov.get("motion_brick") or {}
    if isinstance(out.get("effectcraft_overlay"), dict):
        ol = dict(out["effectcraft_overlay"])
        if not include_archived:
            if isinstance(ol.get("reusable_templates"), list):
                ol["reusable_templates"] = [
                    t for t in ol["reusable_templates"]
                    if not (isinstance(ec_ov.get(str(t).lower()), dict) and ec_ov[str(t).lower()].get("archived") is True)
                ]
            if isinstance(ol.get("effectcraft_template_props"), dict):
                ol["effectcraft_template_props"] = {
                    k: v for k, v in ol["effectcraft_template_props"].items()
                    if not (isinstance(ec_ov.get(str(k).lower()), dict) and ec_ov[str(k).lower()].get("archived") is True)
                }
            if isinstance(ol.get("chrome_templates"), list):
                ol["chrome_templates"] = [
                    t for t in ol["chrome_templates"]
                    if not (isinstance(ch_ov.get(str(t).lower()), dict) and ch_ov[str(t).lower()].get("archived") is True)
                ]
        else:
            archived_ec = {
                k: {
                    "archived": True,
                    "archived_at": v.get("archived_at"),
                    "archive_reason": v.get("archive_reason"),
                }
                for k, v in ec_ov.items()
                if isinstance(v, dict) and v.get("archived") is True
            }
            archived_ch = {
                k: {
                    "archived": True,
                    "archived_at": v.get("archived_at"),
                    "archive_reason": v.get("archive_reason"),
                }
                for k, v in ch_ov.items()
                if isinstance(v, dict) and v.get("archived") is True
            }
            if archived_ec:
                ol["archived_effectcraft_templates"] = archived_ec
            if archived_ch:
                ol["archived_chrome_templates"] = archived_ch
            if isinstance(ol.get("effectcraft_template_props"), dict):
                flagged_props = {}
                for k, v in ol["effectcraft_template_props"].items():
                    rec = ec_ov.get(str(k).lower())
                    if isinstance(rec, dict) and rec.get("archived") is True and isinstance(v, dict):
                        flagged_props[k] = {
                            **v,
                            "archived": True,
                            "archived_at": rec.get("archived_at"),
                            "archive_reason": rec.get("archive_reason"),
                        }
                    else:
                        flagged_props[k] = v
                ol["effectcraft_template_props"] = flagged_props
        out["effectcraft_overlay"] = ol
    if isinstance(out.get("motion_templates"), list):
        if not include_archived:
            out["motion_templates"] = [
                m for m in out["motion_templates"]
                if not (isinstance(m, dict) and isinstance(mb_ov.get(str(m.get("template") or "").lower()), dict) and mb_ov[str(m.get("template") or "").lower()].get("archived") is True)
            ]
        else:
            flagged_mt = []
            for m in out["motion_templates"]:
                if isinstance(m, dict):
                    rec = mb_ov.get(str(m.get("template") or "").lower())
                    if isinstance(rec, dict) and rec.get("archived") is True:
                        flagged_mt.append({
                            **m,
                            "archived": True,
                            "archived_at": rec.get("archived_at"),
                            "archive_reason": rec.get("archive_reason"),
                        })
                        continue
                flagged_mt.append(m)
            out["motion_templates"] = flagged_mt
    return out


@router.get("/reels/api/system")
async def api_system_manifest(channel_id: Optional[str] = None):
    import channels as _ch
    import reels_routes as _rr
    os.makedirs(_rr.BGM_DIR, exist_ok=True)
    bgm = sorted([f for f in os.listdir(_rr.BGM_DIR) if f.lower().endswith((".mp3", ".wav", ".m4a", ".ogg"))])
    active_cid = (str(channel_id or "").strip() or _ch.DEFAULT_CHANNEL_ID)
    try:
        ch = _ch.get_channel(active_cid)
    except _ch.ChannelError:
        ch = _ch.get_channel_or_default(_ch.DEFAULT_CHANNEL_ID)
    ch_list = [
        {
            "channel_id": c["channel_id"],
            "display_name": c["display_name"],
            "language": c["language"],
            "rtl": c["rtl"],
            "enabled_platforms": c["enabled_platforms"],
        }
        for c in _ch.list_channels()
    ]
    return {
        "service": "reels-studio",
        "version": STUDIO_VERSION,
        "docs_ui": "/reels/docs",
        "visual_aspect_policy": SERVER_CAPABILITIES.get("visual_aspect_policy"),
        "mcp_image_upload": SERVER_CAPABILITIES.get("mcp_image_upload"),
        "editor_attribution": SERVER_CAPABILITIES.get("editor_attribution"),
        "channel_isolation": {
            "required_on_create": True,
            "header_fallback": "X-Reel-Channel",
            "default_legacy_channel": _ch.DEFAULT_CHANNEL_ID,
            "platform_toggles_enforced": True,
            "brand_leak_gate": "CROSS_CHANNEL_BRAND_LEAK",
        },
        "channels": ch_list,
        "active_channel_id": ch["channel_id"],
        "endpoints": {
            "list_channels": "GET /reels/api/channels",
            "create_channel": "POST /reels/api/channels",
            "get_channel": "GET /reels/api/channels/{channel_id}",
            "update_channel": "PUT /reels/api/channels/{channel_id}",
            "list_reels": "GET /reels/api/list (query: format=, status=, editor=, channel_id=)",
            "create_reel": "POST /reels/api/create (requires editor= and channel_id= or headers)",
            "get_reel": "GET /reels/api/{reel_id}",
            "update_reel": "PUT /reels/api/{reel_id}",
            "upload_asset": "POST /reels/api/{reel_id}/upload",
            "upload_scene_image": "POST /reels/api/{reel_id}/scenes/{scene_id}/image (multipart file -> scenes/{scene_id} + work/brolls/{scene_id}, records source dimensions)",
            "get_file": "GET /reels/files/{reel_id}/{file_name}",
            "list_reel_files": "GET /reels/api/{reel_id}/files (lists reel_files and viedit work_files with broll_asset paths and sizes)",
            "get_edit_plan": "GET /reels/api/{reel_id}/edit-plan",
            "upload_edit_plan": "POST /reels/api/{reel_id}/edit-plan (rejects opposite-aspect snippets)",
            "brief": "GET /reels/api/{reel_id}/brief (MCP: get_reel_brief — design context in one call)",
            "validate_plan": "POST /reels/api/{reel_id}/plan/validate (MCP: validate_reel_plan — no side effects)",
            "plan_versions": "work/plans/plan_vN.json (archived on every edit-plan save)",
            "auto_plan": "POST /reels/api/{reel_id}/auto-plan (MCP: build_reel_plan — timings scaffold, NOT the creative path)",
            "reset_reel": "POST /reels/api/{reel_id}/reset (dry-run without confirm=true; resets to script + VO, archives removed files)",
            "restore_reel": "POST /reels/api/{reel_id}/restore/{reset_id} (restores archived snapshot)",
            "list_resets": "GET /reels/api/{reel_id}/resets (lists available restore snapshots)",
            "delete_reel": "DELETE /reels/api/{reel_id}",
            "render_reel": "POST /reels/api/{reel_id}/render (body: review, force; aspect mismatch returns 409)",
            "review_reel": "POST /reels/api/{reel_id}/review",
            "get_reel_review": "GET /reels/api/{reel_id}/review",
            "generate_cover": "POST /reels/api/{reel_id}/generate-cover (unified cover.jpg for both thumb & post)",
            "generate_bg": "POST /reels/api/{reel_id}/generate-bg",
            "generate_scenes": "POST /reels/api/{reel_id}/generate-scenes (media_type=image|video, scenes[])",
            "publish_all": "POST /reels/api/{reel_id}/publish/all",
            "publish_platform": "POST /reels/api/{reel_id}/publish/{youtube|facebook|instagram|tiktok}",
            "list_templates": "GET /reels/api/templates",
            "catalog_categories": "GET /reels/api/catalog/categories",
            "catalog_search": "GET /reels/api/catalog/search?q=&category=&library=&aspect=9:16|16:9 (default 9:16)",
            "catalog_recipes": "GET /reels/api/catalog/snippets/{snippet_ids}?theme=flow-images|flow-videos&aspect=9:16|16:9",
            "list_custom_snippets": "GET /reels/api/catalog/custom?include_archived=false",
            "register_custom_snippet": "POST /reels/api/catalog/custom",
            "delete_custom_snippet": "DELETE /reels/api/catalog/custom/{snippet_id}",
            "archive_library_item": "POST /reels/api/library/archive ({kind, id, reason?})",
            "restore_library_item": "POST /reels/api/library/restore ({kind, id})",
            "audio_timing": "GET /reels/api/{reel_id}/audio-timing",
            "capabilities": "GET /reels/api/capabilities",
            "list_bgm": "GET /reels/api/bgm",
            "upload_bgm": "POST /reels/api/bgm/upload",
            "delete_bgm": "DELETE /reels/api/bgm/{file_name}",
            "list_fonts": "GET /reels/api/fonts",
            "upload_font": "POST /reels/api/fonts/upload",
            "delete_font": "DELETE /reels/api/fonts/{file_name}",
            "handwriting_guide": "GET /reels/api/handwriting/guide",
            "handwriting_hands": "GET|POST /reels/api/handwriting/hands",
            "handwriting_validate": "POST /reels/api/handwriting/validate",
            "handwriting_preview": "POST /reels/api/handwriting/preview",
            "handwriting_render": "POST /reels/api/handwriting/render",
            "handwriting_files": "GET /reels/files/handwriting/{job_id}/{file_name}",
            "montage_jobs": "GET|POST /montage/api/jobs",
            "montage_job": "GET|DELETE /montage/api/jobs/{job_id}",
            "montage_status": "GET /montage/api/jobs/{job_id}/status",
            "montage_analysis": "GET /montage/api/jobs/{job_id}/analysis",
            "montage_edl": "GET|PUT /montage/api/jobs/{job_id}/edl",
            "montage_proxy": "POST /montage/api/jobs/{job_id}/proxy",
            "montage_approve": "POST /montage/api/jobs/{job_id}/approve (owner-only)",
            "montage_render": "POST /montage/api/jobs/{job_id}/render",
            "montage_review": "POST /montage/api/jobs/{job_id}/review (owner-only)",
            "montage_files": "GET /montage/api/jobs/{job_id}/files/{rel_path}",
            "create_session": "POST /reels/api/session",
            "delete_session": "DELETE /reels/api/session",
            "get_queue": "GET /reels/api/queue",
            "cancel_job": "POST /reels/api/queue/{job_id}/cancel",
            "delete_queue_job": "DELETE /reels/api/queue/{job_id}",
            "clear_queue": "POST /reels/api/queue/clear",
            "system_manifest": "GET /reels/api/system",
        },
        "preset_fields": [
            "format", "template_id", "art_style", "caption_style", "audience_tone",
            "bgm_track", "bgm_offset_sec", "cover_mode", "hook_line1", "hook_line2",
            "publish_mode", "publish_platforms", "scheduled_at", "post_prompt",
        ],
        "art_styles": ART_STYLES,
        "finishing_presets": SERVER_CAPABILITIES.get("finishing_presets"),
        "broll_transitions": SERVER_CAPABILITIES.get("broll_transitions"),
        "ken_burns": SERVER_CAPABILITIES.get("ken_burns"),
        "format_rules": {
            "default": "reel",
            "reel": {"aspect_ratio": "9:16", "dimensions": "1080x1920", "cover_aspect": "9:16", "post_image_aspect": "9:16"},
            "long": {"aspect_ratio": "16:9", "dimensions": "1920x1080", "cover_aspect": "16:9", "post_image_aspect": "16:9"},
        },
        "templates": TEMPLATES_CATALOG,
        "bgm_tracks": bgm,
        "chrome_cdp": "http://127.0.0.1:9223",
        "platforms": ch.get("handles") or {},
        "enabled_platforms": ch.get("enabled_platforms") or {},
        "audio_protocol": {
            "sample_rate": 48000,
            "channels": 2,
            "lead_silence_sec": 0.15,
            "bgm_volume": 0.25,
            "bgm_generator": "https://www.flowmusic.app/ (CDP 9223)",
            "bgm_style_rule": ch.get("bgm_style_rule") or "",
        },
        "rate_limits": {
            "window_sec": 600,
            "auto_plan": 60,
            "review": 120,
            "render": 60,
            "flow_media": 60,
            "publish": 60,
            "mcp_tool": 120,
        },
        "cover_protocol": {
            "source": "google_flow_from_thumb_prompt_txt",
            "renderer": "make_reel_thumb.py",
            "fallback": "keep existing thumb.jpg when cover_mode=keep",
        },
    }


# ---------- Media session ----------

