"""MCP tool specifications, dispatcher, and Streamable HTTP endpoint (/reels/mcp)."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import os
import re
import secrets
import shutil
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

import artcraft_renderer
import bgm_catalog
import motion_lane_renderer
import chrome_overlay_renderer
import job_queue
import overlay_renderer
import overlay_templates
import rate_limit
import reel_review
import snippet_catalog

from reels_capabilities import MAX_IMAGE_UPLOAD_MB, SERVER_CAPABILITIES

MAX_IMAGE_UPLOAD_BYTES = MAX_IMAGE_UPLOAD_MB * 1024 * 1024
router = APIRouter()

MCP_TOOLS_SPEC = [
    {
        "name": "get_flow_json_prompt_guide",
        "description": "Canonical guide for writing Flow JSON plate prompts (schema A 'typography_and_layout' and schema B 'coordinate_system'+'elements[]'). Returns the guide text, the coordinate system, the reserved bands in fractions, and ready templates. Read this before hand-authoring a plate prompt with baked Arabic typography or explicit placement.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "build_flow_json_prompt",
        "description": "Build a valid Flow JSON plate prompt from a subject/title/CTA. schema='B' (default) emits coordinate-controlled elements; schema='A' emits the sectioned shape. Placement is chosen to satisfy the band contract automatically.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "schema": {"type": "string", "enum": ["A", "B"]},
                "title": {"type": "string"},
                "cta": {"type": "string"},
                "subject": {"type": "string"},
                "ground": {"type": "string"},
                "sky": {"type": "string"},
            },
            "required": [],
        },
    },
    {
        "name": "validate_flow_json_prompt",
        "description": "Validate a Flow JSON prompt against the placement contract before spending a generation. Returns valid/errors plus reason codes FLOW_JSON_INVALID_BOX, FLOW_JSON_TEXT_OUT_OF_BAND, FLOW_JSON_TYPOGRAPHY_EMPTY, FLOW_JSON_MISSING_COORDINATE_SYSTEM.",
        "inputSchema": {
            "type": "object",
            "properties": {"prompt": {"type": ["object", "string"]}},
            "required": ["prompt"],
        },
    },
    {
        "name": "get_capabilities",
        "description": (
            "Get full server capabilities: strict visual profiles (flow-images, flow-videos, snippet-only), "
            "Pop Caption presets (lalezar + optional word-pill), 12 native Skia b-roll transitions (ink-wash, paper-tear, "
            "whip-pan, zoom-through, light-leak-flash, iris-focus), 9 Ken Burns modes, cameraMotion & cameraImpacts, "
            "blendModes, layer choreography (enterAnim/exitAnim), 2.5D behind-subject fgCutoutAsset layering, "
            "12 atmospheric/audio-reactive visualEffects, 15 colorPresets + postGrade, 12 Chrome WebGL/PixiJS/Three.js/OGL/Lottie "
            "overlays with exact parameter schemas, GPU preprocessing lane (Depth Anything V2, BiRefNet, LaMa, 2.5D parallax, RIFE), "
            "5 curated finishing_presets, RTL progressBar/brandBadge/autoSfx, and the 65 Skia Snippet Catalog."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {"type": "string"},
                "include_archived": {"type": "boolean", "default": False, "description": "Include temporarily archived built-in templates/overlays/bricks."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "browse_snippet_catalog",
        "description": "Browse all 65 Skia-rendered snippet libraries (core, rve, skia, dataviz, stories), categories, PNG previews, culori parchment palettes, Iconify icons, and skia-canvas-draw drawing guidance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "library": {"type": "string", "description": "Optional library filter: core, rve, skia, dataviz, stories"},
                "include_archived": {"type": "boolean", "default": False, "description": "Include temporarily archived custom snippets."},
            },
        },
    },
    {
        "name": "search_snippets",
        "description": "Search across the 65 Skia-rendered modular visual snippets (including skia-live-magnifier, skia-before-after-wipe, skia-chapter-ribbon, skia-manuscript-quote, Arabic calligraphy, Egypt/Nile geo maps, path trace/morph, D3 topo/Voronoi/Sankey/force, Matter.js physics, Editorial/Documentary overlays, Multi-Visual PiP/Split-Frame, Diegetic UI & hooks, and skia-canvas-draw) by concept, narrative_role, category, library, or id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional Arabic or English concept query (e.g. 'timeline history', 'map pin', 'before after', 'fact check')"},
                "narrative_role": {"type": "string", "enum": ["hook", "time-jump", "location", "proof", "compare", "reveal", "data", "atmosphere", "cta"], "description": "Filter by storytelling beat role"},
                "category": {"type": "string", "description": "Optional category slug filter (e.g. editorial, compositing, ui, charts, diagrams)"},
                "library": {"type": "string", "description": "Optional library filter"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "aspect": {"type": "string", "description": "Target aspect. Defaults to 9:16 (reels); pass 16:9/long only for long videos."},
                "limit": {"type": "integer", "description": "Max results (default 20, max 100)"},
                "include_archived": {"type": "boolean", "default": False, "description": "Include temporarily archived custom snippets."},
            },
        },
    },
    {
        "name": "get_snippet_recipe",
        "description": "Get modifiable_props, real example props, agent guidance, native aspect, and transparent placement-ready edit_plan.json snippets for one or more snippet_ids. Defaults to aspect='9:16' for reels.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "snippet_ids": {"type": "array", "items": {"type": "string"}, "description": "List of snippet IDs from search_snippets"},
                "theme": {"type": "string", "enum": ["flow-images", "flow-videos", "snippet-only"], "description": "Visual profile (default flow-images)"},
                "aspect": {"type": "string", "description": "Target aspect. Defaults to 9:16 (reels); pass 16:9/long only for long videos."},
            },
            "required": ["snippet_ids"],
        },
    },
    {
        "name": "list_custom_snippets",
        "description": "List all custom agent-registered skia-canvas-draw presets saved in data/custom_snippets.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_archived": {"type": "boolean", "default": False, "description": "Include temporarily archived custom snippets."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "register_custom_snippet",
        "description": "Save a reusable custom skia-canvas-draw preset into the catalog (persisted to data/custom_snippets.json) and auto-render its PNG preview so any edit_plan can reference it by id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Unique slug (^[a-z0-9][a-z0-9-]{1,63}$), e.g. 'dna-helix-diagram'"},
                "title": {"type": "string", "description": "Human-readable title"},
                "category": {"type": "string", "description": "Category (diagrams, charts, stats, quotes, backgrounds, outros)"},
                "description": {"type": "string", "description": "Short description of what it visualizes"},
                "palette": {"type": "string", "description": "Optional default palette: parchment, dark, editorial, cyber, emerald, sunset, minimal"},
                "commands": {"type": "array", "items": {"type": "object"}, "description": "Array of DrawCommand objects for skia-canvas-draw"},
                "defaultProps": {"type": "object", "description": "Optional extra default props (title, kicker, coordSpace, accent, bgColor, etc.)"},
            },
            "required": ["id", "title", "commands"],
        },
    },
    {
        "name": "delete_custom_snippet",
        "description": "Remove a custom agent-registered snippet from the catalog (built-in snippets cannot be deleted).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "snippet_id": {"type": "string", "description": "Custom snippet ID to delete"},
            },
            "required": ["snippet_id"],
        },
    },
    {
        "name": "inspect_reel_audio",
        "description": "Analyze actual vo.wav duration, silence pauses, spoken phrases, and recommended 4-6s scene windows for a reel so captions and snippets sync with speech.",
        "inputSchema": {
            "type": "object",
            "properties": {"reel_id": {"type": "string"}},
            "required": ["reel_id"],
        },
    },
    {
        "name": "transcribe_reel_audio",
        "description": (
            "Transcribe a reel's vo.wav locally on GPU using whisper-large-v3-turbo (transcribe_cpp CUDA), "
            "cache work/asr.json for deterministic CAPTION_ASR_DRIFT review governance, return timestamped "
            "segments + script-aligned captions, and optionally write aligned captions directly into edit_plan.json."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "language": {"type": "string", "default": "ar", "description": "Spoken language code (default 'ar')."},
                "force": {"type": "boolean", "default": False, "description": "Re-run Whisper even if cached work/asr.json is newer than vo.wav."},
                "apply_captions": {"type": "boolean", "default": False, "description": "When true, write aligned captions directly to edit_plan.json."},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "preprocess_reel_parallax",
        "description": (
            "Generate a 2.5D depth-sliced parallax MP4 clip from a Flow still using Depth Anything V2 (small/base) "
            "+ BiRefNet foreground cutout + LaMa background inpainting on the serialized GPU lane."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string"},
                "asset": {"type": "string", "description": "Optional source image filename/path if different from scene_id."},
                "depth_model": {"type": "string", "enum": ["small", "base"], "default": "small"},
                "use_cutout_lama": {"type": "boolean", "default": True},
                "duration_sec": {"type": "number", "default": 4.0},
                "fps": {"type": "integer", "default": 30},
                "motion": {"type": "string", "enum": ["dolly-pan", "orbit", "zoom-in", "vertical-drift"], "default": "dolly-pan"},
                "strength": {"type": "number", "default": 1.0},
                "wait": {"type": "boolean", "default": False},
            },
            "required": ["reel_id", "scene_id"],
        },
    },
    {
        "name": "preprocess_reel_cutout",
        "description": "Extract a BiRefNet foreground RGBA cutout (*_fg.png) and LaMa-inpainted background from a scene still on the GPU lane. Reference the cutout in edit_plan.json via brolls[].fgCutoutAsset + place snippets/overlays on layer='between-bg-and-fg' for 2.5D behind-subject typography and effects.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string"},
                "asset": {"type": "string"},
                "inpaint_bg": {"type": "boolean", "default": True},
                "dilate_px": {"type": "integer", "default": 14},
                "wait": {"type": "boolean", "default": False},
            },
            "required": ["reel_id", "scene_id"],
        },
    },
    {
        "name": "preprocess_reel_paper",
        "description": "Warp a still plate along a crease photo normal map with a decaying amplitude, relight from a fixed Lambert key light, and write brolls/<scene_id>_paper.mp4 on the serialized GPU lane.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string", "description": "Output basename; writes brolls/<scene_id>_paper.mp4"},
                "asset": {"type": "string", "description": "Bare filename in brolls/ for the still plate."},
                "crease_asset": {"type": "string", "description": "Bare filename in brolls/ for the mid-grey crease photo."},
                "duration_sec": {"type": "number", "description": "Clip length in seconds (typically 1.0 to 3.0)."},
                "fps": {"type": "integer", "default": 30},
                "strength": {"type": "number", "default": 30, "description": "Displacement in pixels at t=0."},
                "decay": {"type": "string", "enum": ["easeOutCubic", "easeOutQuad", "easeInOutCubic", "linear"], "default": "easeOutCubic"},
                "light": {
                    "type": "object",
                    "description": "Key light direction and intensity.",
                    "properties": {
                        "azimuth": {"type": "number", "default": 315},
                        "elevation": {"type": "number", "default": 35},
                        "intensity": {"type": "number", "default": 0.85},
                    },
                },
                "resolution": {"type": "string", "default": "1080x1920"},
                "wait": {"type": "boolean", "default": False},
            },
            "required": ["reel_id", "scene_id", "asset", "crease_asset", "duration_sec"],
        },
    },
    {
        "name": "upload_motion_template_asset",
        "description": "Upload a PNG/JPEG image asset for a custom motion template so beats can reference it via 'asset:<name>' instead of inlining base64 data URIs. Accepts either 'file_path' or 'data_base64'.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "template_id": {"type": "string"},
                "name": {"type": "string", "description": "Asset key referenced as 'asset:<name>' in props."},
                "file_path": {"type": "string", "description": "Local path to PNG/JPEG image file to upload."},
                "data_base64": {"type": "string", "description": "Base64-encoded PNG/JPEG image bytes (alternative to file_path for remote MCP callers)."},
                "content_type": {"type": "string", "enum": ["image/png", "image/jpeg"]},
            },
            "required": ["template_id", "name"],
        },
    },
    {
        "name": "interpolate_reel_video",
        "description": "Smooth a 3-4s flow-videos clip to 30 or 60 fps via RIFE/MCI on the serialized GPU lane.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string"},
                "asset": {"type": "string"},
                "target_fps": {"type": "integer", "default": 60},
                "wait": {"type": "boolean", "default": False},
            },
            "required": ["reel_id", "scene_id"],
        },
    },
    {
        "name": "render_overlay",
        "description": (
            "Render a transparent local EffectCraft motion overlay (ProRes 4444 .mov with verified RGBA alpha) "
            "into work/overlays/{scene_id}.mov. Supports custom agent-authored EffectCraft JSX ('jsx'), "
            "EffectCraft CLI command arrays ('commands'), or a reusable template ('template' + 'values')."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string"},
                "duration_sec": {"type": "number", "description": "Shot duration in seconds (must match end_sec - start_sec)."},
                "jsx": {"type": "string", "description": "Custom EffectCraft After Effects-style JSX drawing & animation script."},
                "commands": {"type": "array", "items": {"type": "object"}, "description": "Array of EffectCraft CLI {command, params} objects."},
                "template": {
                    "type": "string",
                    "description": (
                        f"Optional reusable template id (EffectCraft: {', '.join(overlay_templates.OVERLAY_TEMPLATES)}; "
                        f"Chrome WebGL lane: {', '.join(chrome_overlay_renderer.CHROME_TEMPLATES)})."
                    ),
                },
                "engine": {"type": "string", "enum": ["effectcraft", "chrome", "artcraft"], "description": "Optional renderer engine (auto-routed to 'chrome' for pixi-*/three-*/ogl-*/lottie-*/particles-* templates, or 'artcraft' when vectorcraft_steps/parts/anicraft_steps are provided)."},
                "vectorcraft_steps": {"type": "array", "items": {"type": "object"}, "description": "Optional Stage 1 VectorCraft {command, params} steps (when engine='artcraft')."},
                "parts": {"type": "array", "items": {"type": "object"}, "description": "Optional multi-part VectorCraft SVGs [{name, steps}] (when engine='artcraft')."},
                "vector_assets": {"type": "array", "items": {"type": ["string", "object"]}, "description": "Optional library SVGs by name (e.g. ['lucide:compass', 'my_icon.svg'] or [{name, color?}]) from list_vectors."},
                "anicraft_steps": {"type": "array", "items": {"type": "object"}, "description": "Optional Stage 2 AniCraft {cmd, params} steps (when engine='artcraft')."},
                "values": {"type": "object", "description": "Template parameter values (strictly validated; unknown or out-of-range props raise named errors)."},
                "preset": {"type": "string", "description": "Optional EffectCraft preset name (.ecpreset in libraries/ecpresets/ or built-in preset ID from list_effectcraft_presets)."},
                "preset_layers": {"type": "array", "items": {"type": "string"}, "description": "Optional target layer names for preset application."},
                "output_format": {"type": "string", "enum": ["prores", "webm"], "default": "prores", "description": "Output RGBA video format: 'prores' (.mov ProRes 4444, default) or 'webm' (VP9 RGBA)."},
                "max_render_sec": {"type": "number", "description": "Optional render-time budget guard in seconds (default 180s; 90s for camera-3d-orbit)."},
                "comp": {"type": "string", "description": "Composition name to render (default Overlay; auto-detected if different)."},
                "fps": {"type": "integer", "default": 30},
                "wait": {"type": "boolean", "description": "Wait synchronously for completion (capped at 50s; if still running, returns {status:'running', job_id, timed_out_waiting:true} so you can poll get_queue). For long renders (Chrome WebGL, ArtCraft, heavy EffectCraft like gold-seal), pass wait=false and poll get_queue."},
            },
            "required": ["reel_id", "scene_id", "duration_sec"],
        },
    },
    {
        "name": "preview_overlay",
        "description": (
            "Render fast transparent candidate PNG stills + a checkerboard contact sheet (contact_sheet.png) "
            "for an EffectCraft overlay (template, jsx, commands, or preset) before committing to a full ProRes/WebM render."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string", "default": "preview"},
                "duration_sec": {"type": "number", "default": 3.0},
                "template": {"type": "string", "description": f"Optional EffectCraft template id ({', '.join(overlay_templates.OVERLAY_TEMPLATES)})."},
                "values": {"type": "object", "description": "Template parameter values (strictly validated)."},
                "jsx": {"type": "string", "description": "Optional custom EffectCraft JSX script."},
                "commands": {"type": "array", "items": {"type": "object"}, "description": "Optional EffectCraft CLI commands array."},
                "preset": {"type": "string", "description": "Optional .ecpreset or built-in preset name."},
                "preset_layers": {"type": "array", "items": {"type": "string"}, "description": "Optional layer names for preset."},
                "comp": {"type": "string", "default": "Overlay"},
                "fps": {"type": "integer", "default": 30},
                "times": {"type": "array", "items": {"type": "number"}, "description": "Optional list of timestamps (sec) to sample (defaults to 15%, 50%, 85% of duration)."},
                "max_side": {"type": "integer", "default": 720, "description": "Max pixel dimension for preview stills (default 720 for speed)."},
                "max_render_sec": {"type": "number", "default": 60.0, "description": "Render-time budget guard in seconds (default 60s)."},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "list_effectcraft_effects",
        "description": (
            "Discover built-in EffectCraft effects, categories, and exact parameter names/defaults/ranges "
            "directly from the installed effectcraft-cli binary (no guessing JSX property paths)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "filter": {"type": "string", "description": "Optional substring filter matching effect id, name, category, or parameter name (e.g. 'glow', 'particle', 'echo', 'bevel')."},
                "category": {"type": "string", "description": "Optional effect category filter (e.g. 'Stylize', 'Simulation', 'Generate', 'Time', 'Perspective')."},
                "include_params": {"type": "boolean", "default": True, "description": "Include full parameter schemas (default true; set false for compact param_names list)."},
                "limit": {"type": "integer", "default": 100, "description": "Max effects returned (1..500, default 100)."},
            },
        },
    },
    {
        "name": "list_effectcraft_presets",
        "description": "List custom .ecpreset files installed in libraries/ecpresets/ and EffectCraft built-in animation presets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "filter": {"type": "string", "description": "Optional substring filter."},
                "category": {"type": "string", "description": "Optional category filter."},
            },
        },
    },
    {
        "name": "save_effectcraft_preset",
        "description": "Save a designer-authored .ecpreset file into libraries/ecpresets/ so agents can invoke it by name via render_overlay(preset=...).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Preset name (without .ecpreset extension)."},
                "content_base64": {"type": "string", "description": "Base64-encoded .ecpreset bytes."},
                "content_json": {"type": "object", "description": "JSON object to serialize as .ecpreset."},
                "content": {"type": "string", "description": "Plain text .ecpreset content."},
            },
            "required": ["name"],
        },
    },
    {
        "name": "get_artcraft_guide",
        "description": "Return the compact ArtCraft (VectorCraft -> AniCraft -> EffectCraft) guide, syntax gotchas, and optional live CLI command schemas.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tool": {"type": "string", "enum": ["vectorcraft", "anicraft", "effectcraft"], "description": "Optional CLI tool to query live command schemas for."},
                "filter": {"type": "string", "description": "Optional substring filter for command IDs/labels."},
            },
        },
    },
    {
        "name": "craft_animated_element",
        "description": "Run the 1/2/3-stage ArtCraft pipeline (VectorCraft -> AniCraft -> EffectCraft) to produce standalone Lottie/SVG/WebP/APNG/sprite-sheet assets or reel-scoped RGBA ProRes 4444 / VP9 WebM overlays. Call get_artcraft_guide first if unsure of CLI command schemas.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_format": {"type": "string", "enum": list(artcraft_renderer.SUPPORTED_OUTPUT_FORMATS), "default": "prores", "description": "Target format: prores (.mov RGBA, default for reel overlays), webm (VP9 RGBA), lottie (.json), webp, apng, svg, png, or sprite-sheet."},
                "width": {"type": "integer", "description": "Canvas width (defaults to 1080/1920 for reel_id or 512 standalone)."},
                "height": {"type": "integer", "description": "Canvas height (defaults to 1920/1080 for reel_id or 512 standalone)."},
                "fps": {"type": "integer", "default": 30},
                "duration_sec": {"type": "number", "default": 3.0},
                "vectorcraft_steps": {"type": "array", "items": {"type": "object"}, "description": "Stage 1 VectorCraft {command, params} steps."},
                "parts": {"type": "array", "items": {"type": "object"}, "description": "Stage 1 multi-part VectorCraft exports [{name, steps}]."},
                "vector_assets": {"type": "array", "items": {"type": ["string", "object"]}, "description": "Optional library SVGs by name (e.g. ['lucide:compass', 'my_icon.svg'] or [{name, color?}]) from list_vectors."},
                "anicraft_steps": {"type": "array", "items": {"type": "object"}, "description": "Stage 2 AniCraft {cmd, params} steps (0-based frame indices)."},
                "effectcraft_steps": {"type": "array", "items": {"type": "object"}, "description": "Stage 3 EffectCraft {command, params} steps."},
                "jsx": {"type": "string", "description": "Optional Stage 3 EffectCraft JSX script."},
                "comp": {"type": "string", "default": "Overlay"},
                "auto_import_svg": {"type": "boolean", "default": True, "description": "Auto-import Stage 1 SVGs into AniCraft via file.import."},
                "reel_id": {"type": "string", "description": "Optional reel slug to save output under data/reels/{reel_id}/."},
                "scene_id": {"type": "string", "description": "Optional scene_id when saving a reel overlay."},
                "qa_sheet": {"type": "boolean", "default": False, "description": "Generate a 5-frame QA contact sheet PNG and return qa_sheet_url."},
                "wait": {"type": "boolean", "description": "Defaults to false for video/multi-stage renders (queued on render lane) and true for fast VectorCraft/Lottie exports."},
            },
        },
    },
    {
        "name": "generate_reel_cover",
        "description": "Generate unified cover.jpg (used for both thumbnail and social post) via Google Flow (Chrome CDP 9223) using cover_prompt.txt or custom Flow JSON prompt. Must include a large Arabic title AND a smaller Arabic description.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "prompt": {"type": "string"},
                "prompt_version": {"type": "integer", "description": "Required prompt_version from GET/PUT reel."},
                "wait": {"type": "boolean"},
            },
            "required": ["reel_id", "prompt_version"],
        },
    },
    {
        "name": "generate_reel_scenes",
        "description": "Generate any # of Flow scene images or 3s-4s Flow scene videos via Chrome CDP 9223. Resolves media_type and duration_sec per scene after each scene is written (video when under a lens, inside a liquid, in motion, or a process happening; otherwise still). Accepts prose OR Flow JSON prompts; for JSON call MCP get_flow_json_prompt_guide (or GET /reels/api/flow-json/guide) and validate_flow_json_prompt first.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "media_type": {"type": "string", "enum": ["image", "video"], "description": "Optional batch fallback when a scene does not specify media_type or motion framing."},
                "scenes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "scene_id": {"type": "string"},
                            "prompt": {"type": "string"},
                            "media_type": {"type": "string", "enum": ["image", "video"]},
                            "framing": {"type": "string"},
                            "placement": {"type": "string", "enum": ["top", "center", "bottom", "fullscreen"]},
                            "duration_sec": {"type": "number", "minimum": 3.0, "maximum": 4.0},
                            "seed": {"type": "integer"},
                        },
                        "required": ["prompt"],
                    },
                },
                "wait": {"type": "boolean"},
            },
            "required": ["reel_id", "scenes"],
        },
    },
    {
        "name": "regenerate_reel_scene",
        "description": "Regenerate a single scene by scene_id from its stored per-scene record on the reel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_id": {"type": "string"},
                "wait": {"type": "boolean"},
            },
            "required": ["reel_id", "scene_id"],
        },
    },
    {
        "name": "generate_reel_bg",
        "description": "Generate a separate reel_bg.jpg via Google Flow (Chrome CDP 9223) for use as the full-timeline Ken Burns video background when background_source='flow'. Aspect is derived from the reel format (9:16 reels, 16:9 long videos).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "prompt": {"type": "string", "description": "Background image prompt (saved to bg_prompt)"},
                "wait": {"type": "boolean"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "list_templates",
        "description": "List strict visual profiles (flow-images, flow-videos), strict Pop Caption templates (lalezar_pop), and cover_prompt_templates.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_fonts",
        "description": "List all built-in and uploaded Arabic/Latin fonts available for captions and motionOverlays.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_vectors",
        "description": "Search/list reusable SVG vector assets in the vector library (custom SVGs in libraries/vectors/ and 2,500+ built-in Lucide icons as 'lucide:<name>'). Pass returned names into craft_animated_element.vector_assets[].",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Substring filter (e.g. 'compass', 'flame', 'scroll')."},
                "source": {"type": "string", "enum": ["all", "custom", "lucide"], "default": "all"},
                "limit": {"type": "integer", "default": 50},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_bgm",
        "description": "List available BGM tracks with acoustic measurements (kind: bed|sting, duration_s, level_dbfs, onsets_per_sec, brightness, end_level_pct, loopable, character, mood, licence, attribution; stings include measured t_hit, audible_start, audible_end, peak_dbfs, suggested_volume; beds include peak_window and quiet_window), how_measured, and selection rules. Only kind='bed' tracks may be used as bgm_track.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "place_sting",
        "description": "Compute a ready bgm_segments entry so a measured BGM sting's hit (t_hit) lands exactly on reveal_sec. Automatically trims long builds via offset_sec when reveal_sec < t_hit or max_build_sec < t_hit.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sting": {"type": "string", "description": "Exact sting filename from list_bgm, or unique substring (e.g. 'panned-sweep', 'riser-wildfire')."},
                "reveal_sec": {"type": "number", "description": "Reel timestamp (seconds) where the main hit must land."},
                "max_build_sec": {"type": ["number", "null"], "description": "Optional max build seconds before the hit; excess build is trimmed via offset_sec."},
                "tail_sec": {"type": ["number", "null"], "description": "Optional tail seconds to keep after the hit (defaults to full audible tail)."},
                "volume": {"type": ["number", "null"], "description": "Optional volume override (defaults to loudness-calibrated suggested_volume)."},
                "fade_in_sec": {"type": "number", "default": 0.0, "description": "Fade-in seconds (default 0.0)."},
                "fade_out_sec": {"type": "number", "default": 0.4, "description": "Fade-out seconds (default 0.4)."},
            },
            "required": ["sting", "reveal_sec"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_sfx",
        "description": "List all bundled SFX clips (viedit/assets/sfx) with measured duration_s, t_hit, audible_start, audible_end, level_dbfs, peak_dbfs, brightness, and raw WAV download URLs (/reels/sfx/<filename>).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_motion_styles",
        "description": "List full-reel motion_lane styles (evidence-board, glass-ui, neon-glow, editorial-cutout, custom), custom agent-submitted motion templates with previews, and the motion_plan.json schema.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_archived": {"type": "boolean", "default": False, "description": "Include temporarily archived built-in motion styles and custom motion templates."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_custom_motion_templates",
        "description": "List all custom agent-submitted motion_lane HTML/CSS/JS templates saved in data/custom_motion_templates.json with their rendered PNG preview URLs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_archived": {"type": "boolean", "default": False, "description": "Include temporarily archived custom motion templates."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "archive_library_item",
        "description": "Temporarily archive (reversible hide/disable) a visual library item: custom_snippet, custom_motion_template, or built-in motion_style. Archived items are excluded from default lists/catalogs and rejected in new plans with LIBRARY_ITEM_ARCHIVED, while existing saved plans keep rendering.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": [
                        "custom_snippet",
                        "builtin_snippet",
                        "custom_motion_template",
                        "motion_style",
                        "effectcraft_template",
                        "chrome_overlay",
                        "motion_brick",
                    ],
                    "description": "Library item kind.",
                },
                "id": {"type": "string", "description": "Item ID to archive."},
                "reason": {"type": "string", "description": "Optional reason for archiving."},
            },
            "required": ["kind", "id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "restore_library_item",
        "description": "Restore a previously archived visual library item (custom_snippet, custom_motion_template, or motion_style), removing its archive flags so it reappears identical.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": [
                        "custom_snippet",
                        "builtin_snippet",
                        "custom_motion_template",
                        "motion_style",
                        "effectcraft_template",
                        "chrome_overlay",
                        "motion_brick",
                    ],
                    "description": "Library item kind.",
                },
                "id": {"type": "string", "description": "Item ID to restore."},
            },
            "required": ["kind", "id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "register_custom_motion_template",
        "description": "Submit a reusable custom motion_lane HTML/CSS/JS beat template (saved to data/custom_motion_templates.json) and auto-render its Playwright PNG preview (/static/templates/motion_<id>.png). Use with style='custom' in motion_plan.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Kebab-case template ID (e.g. 'pastel-diorama')."},
                "name": {"type": "string", "description": "Human-readable template name."},
                "description": {"type": "string", "description": "Visual style and usage notes."},
                "tags": {"type": "array", "items": {"type": "string"}, "description": "Search tags."},
                "lang": {"type": "string", "default": "ar", "description": "Default preview language ('ar' or 'en')."},
                "css": {"type": "string", "description": "Scoped CSS string for the template."},
                "render_js": {"type": "string", "description": "JS function body with params (stage, beat, localT, bDur, ctx, ML) that renders the beat deterministically."},
                "assets": {"type": "object", "description": "Optional multi-file assets map (filename -> string content, .svg/.css/.js, max 200KB total)."},
                "sample_beat": {"type": "object", "description": "Optional sample beat ({text, accent_word, subtitle, tone, props}) used to render the preview PNG."},
                "render_preview": {"type": "boolean", "default": True, "description": "Auto-render PNG preview via Playwright (default true)."},
            },
            "required": ["id", "render_js"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_custom_motion_template",
        "description": "Delete a custom agent-submitted motion_lane template by id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "template_id": {"type": "string", "description": "Custom motion template ID to delete."},
            },
            "required": ["template_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_motion_plan",
        "description": "Read the saved motion_plan.json for a reel (mirrors GET /reels/api/{reel_id}/motion-plan). Useful for inspecting beat templates, styles, and dependency audits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string", "description": "Reel slug ID."},
            },
            "required": ["reel_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_library_dependency_index",
        "description": "Scan saved motion_plan.json and edit_plan.json files across reels and return a reverse dependency index (which reels reference each motion_style, custom_motion_template, custom_snippet, or builtin_snippet).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": [
                        "custom_snippet",
                        "builtin_snippet",
                        "custom_motion_template",
                        "motion_style",
                        "effectcraft_template",
                        "chrome_overlay",
                        "motion_brick",
                    ],
                    "description": "Optional filter by library item kind.",
                },
                "id": {"type": "string", "description": "Optional filter by specific item ID."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "save_motion_plan",
        "description": "Validate, optionally Whisper-ASR-align (-0.08s..-0.15s visual-leads-voice), and save motion_plan.json for a reel so render_reel uses the full-reel Playwright motion_lane renderer. Returns align_warnings (MOTION_ALIGN_BEAT_MOVED) if alignment moves any beat > 0.5s.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string", "description": "Reel slug/ID."},
                "plan": {"type": "object", "description": "motion_plan.json object (style, lang, fps, caption_mode, auto_align, tail, beats[], overlays[])."},
                "auto_align": {"type": "boolean", "description": "Override plan.auto_align (default true). Pass false to preserve hand-timed beats verbatim."},
            },
            "required": ["reel_id", "plan"],
            "additionalProperties": False,
        },
    },
    {
        "name": "save_tester_review",
        "description": "Append a version-bound tester review & recommendations entry to data/reels/<reel_id>/tester_reviews.json (survives publish cleanup; unknown version hashes are stored flagged REVIEW_VERSION_UNKNOWN).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string", "description": "Reel slug/ID."},
                "entry": {
                    "type": "object",
                    "description": "Review object: {tester, verdict (ok|needs_changes|fix_first|publishable|do_not_publish), score?, notes?, recommendations?: [{severity, time_range?, recommendation, status?}], evidence?: [], version?: {render_job_id?, plan_hash?, file_hash?}}.",
                },
            },
            "required": ["reel_id", "entry"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_tester_reviews",
        "description": "List append-only tester review entries for a reel (newest first), filterable by version, verdict, tester, or open recommendations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string", "description": "Reel slug/ID."},
                "version": {"type": "string", "description": "Optional render_job_id, plan_hash, or file_hash filter."},
                "verdict": {"type": "string", "description": "Optional verdict filter."},
                "tester": {"type": "string", "description": "Optional tester name filter."},
                "has_open_recommendations": {"type": "boolean", "description": "Optional filter for reviews with open recommendations."},
            },
            "required": ["reel_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "draft_social_post",
        "description": "Create a brand-leak-checked teaser post draft for a reel (YouTube-only, API-only; sending returns POST_UNSUPPORTED with manual copy + cover, zero browser fallback). Bypasses REEL_LOCKED.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string", "description": "Reel slug/ID."},
                "text": {"type": "string", "description": "Teaser post text."},
                "platform": {"type": "string", "default": "youtube", "description": "Target platform (only 'youtube' supported in v1; OFF platforms return PLATFORM_DISABLED)."},
                "cover_file": {"type": "string", "description": "Optional cover image filename inside the reel dir (defaults to cover.*/thumb.*/post.*)."},
                "scheduled_for": {"type": "string", "description": "Optional ISO-8601 timestamp for teaser planning."},
            },
            "required": ["reel_id", "text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "draft_social_comment",
        "description": "Create a brand-leak-checked top-level comment draft for a reel (YouTube-only, API-only; requires approve_social_item before sending). Bypasses REEL_LOCKED.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string", "description": "Reel slug/ID."},
                "text": {"type": "string", "description": "Comment text."},
                "platform": {"type": "string", "default": "youtube", "description": "Target platform (only 'youtube' supported in v1)."},
            },
            "required": ["reel_id", "text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_social_item",
        "description": "Edit a draft/approved/failed social item. Changing text or cover resets status to draft and clears approval; re-runs brand-leak check.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "item_id": {"type": "string"},
                "text": {"type": "string"},
                "cover_file": {"type": "string"},
                "scheduled_for": {"type": "string"},
            },
            "required": ["reel_id", "item_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_social_items",
        "description": "List durable social teaser drafts and YouTube comment items/receipts for a reel (newest first).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "kind": {"type": "string", "enum": ["teaser", "comment"]},
                "platform": {"type": "string"},
                "status": {"type": "string"},
            },
            "required": ["reel_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "approve_social_item",
        "description": "Approve a social item draft for sending (approved_by is always server-derived from the authenticated API key).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "item_id": {"type": "string"},
            },
            "required": ["reel_id", "item_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "send_social_item",
        "description": "Send an approved social item via API (YouTube comments via Data API v3 with read-back verification and PIN_MANUAL_REQUIRED; YouTube teasers return POST_UNSUPPORTED with zero browser fallback). Supports dry_run=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "item_id": {"type": "string"},
                "dry_run": {"type": "boolean", "default": False},
            },
            "required": ["reel_id", "item_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cancel_social_item",
        "description": "Cancel an unsent social item (draft/approved/failed).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "item_id": {"type": "string"},
            },
            "required": ["reel_id", "item_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "post_youtube_comment",
        "description": "Strict alias of send_social_item for an already-approved YouTube comment item_id (never auto-approves; returns verified receipt with PIN_MANUAL_REQUIRED).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "item_id": {"type": "string"},
                "dry_run": {"type": "boolean", "default": False},
            },
            "required": ["reel_id", "item_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "create_agent_task",
        "description": "Create an Agent Meeting Place task (muse/mohamed) for voice, gemini, or muse.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "kind": {"type": "string", "enum": ["voice", "review", "research", "cover", "visual"], "default": "voice"},
                "assignee_role": {"type": "string", "enum": ["instinct", "gemini", "muse"]},
                "reel_id": {"type": "string"},
                "channel_id": {"type": "string", "description": "Target Studio channel_id (defaults to 'taaraf' or caller's scoped channel key)."},
                "parent_task_id": {"type": "string"},
                "topic": {"type": "string"},
                "hook": {"type": "string"},
                "cover_text": {"type": "string"},
                "cover_prompt": {"type": "string"},
                "honesty_limits": {"type": "array", "items": {"type": "string"}},
                "target_duration_sec": {"type": "array", "items": {"type": "number"}},
                "actor_role": {"type": "string", "enum": ["muse", "mohamed"], "default": "muse"},
            },
            "required": ["title"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_agent_tasks",
        "description": "List Agent Meeting Place tasks with optional role/status/reel/since/cursor filters and per-agent summary.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "assignee_role": {"type": "string"},
                "status": {"type": "string"},
                "reel_id": {"type": "string"},
                "channel_id": {"type": "string", "description": "Optional channel_id filter (e.g. 'taaraf')."},
                "since": {"type": "string"},
                "cursor": {"type": "string"},
                "limit": {"type": "integer", "default": 50},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_agent_task",
        "description": "Fetch a single Agent Meeting Place task with deliverables, signature, thread, and audit trail.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "claim_agent_task",
        "description": "Atomically claim a task (2h renewable lease; returns TASK_ALREADY_CLAIMED on conflict).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "actor_role": {"type": "string", "enum": ["instinct", "gemini", "muse", "mohamed"]},
                "lease_seconds": {"type": "integer"},
            },
            "required": ["task_id", "actor_role"],
            "additionalProperties": False,
        },
    },
    {
        "name": "deliver_agent_task",
        "description": "Deliver script/deliverables (and optional note) for a task, moving it to 'delivered'.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "actor_role": {"type": "string", "enum": ["instinct", "gemini", "muse", "mohamed"]},
                "script_text": {"type": "string"},
                "deliverables": {"type": "array", "items": {"type": "object"}},
                "note": {"type": "string"},
            },
            "required": ["task_id", "actor_role"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sign_agent_task",
        "description": "Sign a task done/failed bound to version_signed (VERSION_CONFLICT on stale version; immutable afterwards).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "actor_role": {"type": "string", "enum": ["instinct", "gemini", "muse", "mohamed"]},
                "verdict": {"type": "string", "enum": ["done", "failed"]},
                "version_signed": {"type": "integer"},
                "note": {"type": "string"},
            },
            "required": ["task_id", "actor_role", "verdict"],
            "additionalProperties": False,
        },
    },
    {
        "name": "return_agent_task",
        "description": "Return delivered work with a thread note explaining what is missing (muse/gemini/mohamed).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "actor_role": {"type": "string", "enum": ["muse", "gemini", "mohamed"]},
                "note": {"type": "string"},
                "release_claim": {"type": "boolean", "default": False},
            },
            "required": ["task_id", "actor_role", "note"],
            "additionalProperties": False,
        },
    },
    {
        "name": "append_task_thread",
        "description": "Append a note/question/answer to a task thread (any role; optional attach_to_tester_reviews).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "actor_role": {"type": "string", "enum": ["instinct", "gemini", "muse", "mohamed"]},
                "text": {"type": "string"},
                "kind": {"type": "string", "enum": ["note", "return", "question", "answer"], "default": "note"},
                "attach_to_tester_reviews": {"type": "boolean", "default": False},
            },
            "required": ["task_id", "actor_role", "text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_agent_messages",
        "description": "List Agent Chat coordination messages (supports to='me', unread=true, channel_id, since cursor/id/iso, task_id, reel_id).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "Filter by recipient ('me', 'muse', 'instinct', 'gemini', 'mohamed', 'all')."},
                "unread": {"type": "boolean", "default": False, "description": "If true, return only messages unread by the authenticated agent."},
                "channel_id": {"type": "string", "description": "Optional channel scope filter."},
                "task_id": {"type": "string", "description": "Optional linked task_id filter."},
                "reel_id": {"type": "string", "description": "Optional linked reel_id filter."},
                "since": {"type": "string", "description": "ISO timestamp, message ID, or base64 cursor to fetch newer messages."},
                "cursor": {"type": "string", "description": "Base64 pagination cursor."},
                "limit": {"type": "integer", "default": 50},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "send_agent_message",
        "description": "Send an append-only Agent Chat coordination message. `from` is always derived server-side from the authenticated API key.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "to": {"type": "string", "enum": ["muse", "instinct", "gemini", "mohamed", "all"]},
                "body": {"type": "string", "description": "Message text (max 4000 chars, no secrets)."},
                "channel_id": {"type": "string", "description": "Optional channel_id scope."},
                "task_id": {"type": "string", "description": "Optional linked task_id."},
                "reel_id": {"type": "string", "description": "Optional linked reel_id."},
                "reply_to_id": {"type": "string", "description": "Optional parent message id being replied to."},
            },
            "required": ["to", "body"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mark_agent_messages_read",
        "description": "Mark one or more Agent Chat messages as read by the authenticated agent.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "message_ids": {"type": "array", "items": {"type": "string"}, "description": "List of message IDs to mark read."},
            },
            "required": ["message_ids"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_recommendation_status",
        "description": "Update a recommendation item's status (open|applied|rejected) and decider without altering the original recommendation text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string", "description": "Reel slug/ID."},
                "review_id": {"type": "string", "description": "Review entry ID (e.g. rev_...)."},
                "item_index": {"type": "integer", "description": "0-based recommendation index inside the review."},
                "status": {"type": "string", "enum": ["open", "applied", "rejected"], "description": "New status."},
                "decided_by": {"type": "string", "description": "Who decided (e.g. muse, user, gemini)."},
            },
            "required": ["reel_id", "review_id", "item_index", "status"],
            "additionalProperties": False,
        },
    },
    {
        "name": "preview_motion_stills",
        "description": "Render fast motion_lane preview stills + tiled contact sheet PNG for visual QA before full video render. Pass optional 'plan' to preview an unsaved candidate without saving/flipping the reel's render lane.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string", "description": "Reel slug/ID (uses saved motion_plan.json unless candidate 'plan' is passed)."},
                "plan": {"type": "object", "description": "Optional unsaved candidate motion_plan object to preview without modifying motion_plan.json."},
                "times": {"type": "array", "items": {"type": "number"}, "description": "Optional explicit timestamps (seconds) to capture."},
                "scale": {"type": "number", "default": 0.5, "description": "Preview scale (0.25..1.0, default 0.5)."},
            },
            "required": ["reel_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_bgm_metadata",
        "description": "Update human-authored metadata fields (mood, notes, tags, licence, attribution) on a BGM track in catalog/bgm-catalog.json. Preserved across automatic rescans.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "Exact BGM filename from list_bgm."},
                "mood": {"type": ["string", "null"], "description": "Mood label (e.g. solemn-mystery, urgent-tension)."},
                "notes": {"type": ["string", "null"], "description": "Editorial usage notes."},
                "tags": {"type": ["array", "null"], "items": {"type": "string"}, "description": "List of search/story tags."},
                "licence": {"type": ["string", "null"], "description": "Licence terms (e.g. Pixabay Content License)."},
                "attribution": {"type": ["string", "null"], "description": "Artist/source attribution."},
            },
            "required": ["filename"],
            "additionalProperties": False,
        },
    },
    {
        "name": "preview_bgm_audio",
        "description": "Return a compact base64 MP3 audio sample (default first 12s at 64kbps) for a BGM track so MCP clients can listen to or analyze it without HTTP file access.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "Exact BGM filename from list_bgm."},
                "start_sec": {"type": "number", "default": 0, "description": "Start offset in seconds."},
                "duration_sec": {"type": "number", "default": 12, "description": "Sample duration in seconds (1..30)."},
            },
            "required": ["filename"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_reels",
        "description": "List reels or 16:9 videos on the server.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {"type": "string", "enum": ["reel", "long", "all"], "description": "Filter by format"},
                "status": {"type": "string", "description": "Optional status filter (draft, rendered, published, etc.)"},
                "editor": {"type": "string", "description": "Optional editor/agent name filter (case-insensitive exact match)."},
                "channel_id": {"type": "string", "description": "Optional channel_id filter (e.g. 'taaraf')."},
            },
        },
    },
    {
        "name": "create_reel",
        "description": (
            "Create (or update) a reel folder with metadata + production presets and optional "
            "script_text / cover_prompt text. 'editor' (or X-Reel-Editor HTTP header) is required "
            "when creating a new reel, and optional when updating an existing reel. Binary media "
            "(vo, cover, video) must be uploaded via POST /reels/api/{reel_id}/upload (or upload_reel_cover for cover)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string", "description": "Reel id / slug (required)"},
                "editor": {
                    "type": "string",
                    "description": (
                        "Agent/client name producing this reel (e.g. 'claude-code', 'gemini', 'codex', 'hermes'). "
                        "Required for new reels unless X-Reel-Editor header is set; max 64 chars."
                    ),
                },
                "title": {"type": "string"},
                "category": {"type": "string"},
                "description": {"type": "string"},
                "hashtags": {"type": "string"},
                "script_text": {"type": "string", "description": "Narration script (written to script.txt)"},
                "cover_prompt": {"type": "string", "description": "Unified cover Flow JSON prompt (written to cover_prompt.txt; must declare a large Arabic title + smaller Arabic description)"},
                "thumb_prompt": {"type": "string", "description": "Deprecated alias of cover_prompt"},
                "background_source": {"type": "string", "enum": ["default", "flow"], "description": "Use 'flow' to animate reel_bg.jpg via Ken Burns in brolls[] with transparent snippet overlays"},
                "bg_prompt": {"type": "string", "description": "Prompt for generating reel_bg.jpg via Google Flow"},
                "art_style": {"type": "string"},
                "caption_style": {"type": "string"},
                "audience_tone": {"type": "string"},
                "format": {"type": "string", "enum": ["reel", "long"]},
                "template_id": {"type": "string"},
                "bgm_track": {"type": "string"},
                "bgm_offset_sec": {"type": "string"},
                "bgm_segments": {
                    "type": "array",
                    "description": "Optional multi-track BGM timeline segments [{track, start_sec, end_sec, offset_sec?, fade_in_sec?, fade_out_sec?, volume?}]. Overrides single bgm_track when non-empty; supports both kind='bed' and timed kind='sting' tracks.",
                    "items": {"type": "object"},
                },
                "cover_mode": {"type": "string"},
                "hook_line1": {"type": "string"},
                "hook_line2": {"type": "string"},
                "publish_mode": {"type": "string", "enum": ["render_only", "schedule", "publish_now"], "description": "Post-render action mode"},
                "publish_platforms": {"type": "string"},
                "scheduled_at": {"type": "string"},
                "channel_id": {"type": "string", "description": "Target Studio channel_id (required for new reels unless X-Reel-Channel header or channel-scoped API key is set). Call list_channels first."},
                "force": {"type": "boolean", "description": "Overwrite script/thumb prompt on published/scheduled reels"},
            },
            "required": ["reel_id", "editor", "channel_id"],
        },
    },
    {
        "name": "get_reel",
        "description": "Get metadata, script_text, and cover_prompt_text for a specific reel_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"reel_id": {"type": "string"}},
            "required": ["reel_id"],
        },
    },
    {
        "name": "get_reel_brief",
        "description": (
            "One call with everything needed to DESIGN a reel: script, VO speech phrases and "
            "recommended scene windows, format/aspect, caption bands and limits, allowed fonts/styles, "
            "the plate no-text clause, current plan/review state, per-reason-code fix hints, and the "
            "workflow. Use this instead of assembling context from several tools."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"reel_id": {"type": "string"}},
            "required": ["reel_id"],
        },
    },
    {
        "name": "preview_reel_plan",
        "description": (
            "Render preview PNG stills of a plan (hook/mid/cta by default) using the exact encoder "
            "drawing path, so you can SEE the design before rendering. Pass plan to preview a candidate "
            "without saving it; validation results are returned alongside. Frames come back as data_uri."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "plan": {"type": "object", "description": "Optional candidate plan; omitted = preview the saved plan."},
                "at": {"type": "array", "items": {"type": "number"}, "description": "Explicit timestamps in seconds (wins over frames)."},
                "frames": {"type": "array", "items": {"type": "string"}, "enum": ["hook", "mid", "cta"]},
                "scale": {"type": "number", "description": "0.1-1, default 0.5"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "validate_reel_plan",
        "description": (
            "Validate a candidate edit_plan.json WITHOUT saving or rendering. Returns blocking "
            "failures (schema precheck + review reason codes) with per-code fix hints, plan-independent "
            "pending asset checks, and warnings. Iterate here until ok=true, then upload_edit_plan."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "plan": {"type": "object", "description": "The full edit_plan.json object to validate."},
            },
            "required": ["reel_id", "plan"],
        },
    },
    {
        "name": "get_edit_plan",
        "description": "Fetch work/edit_plan.json for a reel_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"reel_id": {"type": "string"}},
            "required": ["reel_id"],
        },
    },
    {
        "name": "upload_edit_plan",
        "description": "Save or replace work/edit_plan.json for a reel_id. Rejects (409-style) any snippets[] whose native aspect does not match the reel's format: 9:16 reels may only use 1080x1920-native or responsive snippets; 16:9 long videos may only use 1920x1080-native or responsive snippets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "plan": {"type": "object", "description": "Complete EditPlan JSON object"},
            },
            "required": ["reel_id", "plan"],
        },
    },
    {
        "name": "upload_reel_cover",
        "description": f"Upload an existing unified cover image (used for both thumb & post) as cover.<ext> (JPEG/PNG/WebP, max {MAX_IMAGE_UPLOAD_MB} MB). Accepts raw base64 or a data:image/...;base64,... URI. Use this for OAuth-only MCP clients; REST clients can use POST /reels/api/{{reel_id}}/upload with kind=cover.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "image_base64": {"type": "string", "description": "Base64-encoded JPEG/PNG/WebP bytes, optionally a data URI"},
                "mime_type": {"type": "string", "description": "Optional MIME hint (image/jpeg, image/png, image/webp); magic bytes are authoritative"},
            },
            "required": ["reel_id", "image_base64"],
        },
    },
    {
        "name": "upload_reel_broll",
        "description": (
            "Upload a custom b-roll image (jpg/png/webp) or video (mp4/mov/webm/mkv) directly into work/brolls/ so it can be referenced as brolls/<filename> in edit_plan.json. "
            "Supports 3 sources (provide exactly one): (1) data_base64 (raw base64 or data URI), "
            "(2) file_path (local path on server — REQUIRES api_key), or "
            "(3) url (http/https URL — REQUIRES api_key). "
            "REST equivalent: POST /reels/api/{reel_id}/upload with kind=broll."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "name": {"type": "string", "description": "Optional filename stem (e.g. 'scene_01' or 'parchment_bg')"},
                "ext": {"type": "string", "description": "Optional file extension hint (e.g. '.png', '.jpg', '.mp4') when using data_base64"},
                "data_base64": {"type": "string", "description": "Base64-encoded image or video bytes, or data:<mime>;base64,... URI"},
                "file_path": {"type": "string", "description": "Absolute local file path on server (requires api_key)"},
                "url": {"type": "string", "description": "Public HTTP/HTTPS URL to download (requires api_key)"},
                "api_key": {"type": "string", "description": "Server REELS_API_KEY (required when using file_path or url)"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "list_reel_brolls",
        "description": "List all uploaded/generated b-roll images and videos in work/brolls/ for a reel, with dimensions, duration, size, and asset paths.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "delete_reel",
        "description": "Permanently delete a reel package and all of its files (refuses locked/all-platforms-published reels). Matches reset_reel safety: returns a dry-run preview unless confirm=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "confirm": {"type": "boolean", "description": "Set true to permanently delete the reel directory. When false/omitted, returns a dry-run summary."},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "delete_reel_broll",
        "description": "Delete a b-roll image or video from work/brolls/ by filename.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "filename": {"type": "string", "description": "Filename inside work/brolls/ (e.g. 'scene_01.png')"},
            },
            "required": ["reel_id", "filename"],
        },
    },
    {
        "name": "build_reel_plan",
        "description": "DEPRECATED alias of build_reel_scaffold. Heuristic timings scaffold only (keyword-matched scenes/plates): prefer get_reel_brief + authoring edit_plan.json + validate_reel_plan. Builds edit_plan.json from script + VO + presets with Pop Captions (lalezar ONLY) timed to the voiceover. Pass force=true to overwrite an existing plan.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_count": {"type": "integer", "description": "Optional number of scenes (defaults to 2-6 based on VO duration)"},
                "background_source": {"type": "string", "enum": ["default", "flow"], "description": "Optional override: 'flow' generates/uses reel_bg.jpg as Ken Burns background with transparent snippet overlays"},
                "bg_prompt": {"type": "string", "description": "Optional Flow prompt if reel_bg.jpg needs to be generated"},
                "force": {"type": "boolean", "description": "Overwrite an existing edit_plan.json"},
                "wait": {"type": "boolean", "description": "Wait synchronously for completion (default false; returns job_id immediately)"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "build_reel_scaffold",
        "description": "Heuristic timings scaffold: builds a renderable edit_plan.json from script + VO + presets (keyword-matched scenes/plates, VO-synced lalezar captions). NOT the creative path — prefer get_reel_brief + authoring edit_plan.json + validate_reel_plan. Pass force=true to overwrite an existing plan.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scene_count": {"type": "integer", "description": "Optional number of scenes (defaults to 2-6 based on VO duration)"},
                "background_source": {"type": "string", "enum": ["default", "flow"], "description": "Optional override: 'flow' generates/uses reel_bg.jpg as Ken Burns background"},
                "bg_prompt": {"type": "string", "description": "Optional Flow prompt if reel_bg.jpg needs to be generated"},
                "force": {"type": "boolean", "description": "Overwrite an existing edit_plan.json"},
                "wait": {"type": "boolean", "description": "Wait synchronously for completion (default false)"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "render_reel",
        "description": (
            "Run the pre-render review (default) and trigger a background Viedit render. "
            "If the review needs changes the call returns a 409-style error with the modification plan; "
            "pass force=true to render anyway."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "review": {"type": "string", "enum": ["require", "skip"], "description": "Review mode (default require)"},
                "force": {"type": "boolean", "description": "Render even when the review needs changes"},
                "auto_plan": {"type": "boolean", "description": "Build edit_plan.json automatically when missing (default true)"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "publish_reel",
        "description": "Publish rendered final.mp4 immediately to all platforms (YouTube, Facebook, Instagram, TikTok) or selected platforms. Sets status to 'published' on success.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "platforms": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["youtube", "facebook", "instagram", "tiktok"]},
                    "description": "Optional list of platforms (default: all 4 for reel, youtube+facebook for long)",
                },
                "force": {"type": "boolean", "description": "Re-publish even if a URL already exists"},
                "async": {"type": "boolean", "description": "Run asynchronously via queue (default true)"},
                "expected_channel_id": {"type": "string", "description": "Optional safety assertion confirming the reel belongs to this channel_id."},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "schedule_reel",
        "description": (
            "Upload and natively schedule rendered final.mp4 at the exact ISO-8601 timestamp (with timezone) "
            "on platforms supporting native scheduling (YouTube via publishAt, Facebook via scheduled_publish_time). "
            "Refuses immediate publish on unsupported platforms (Instagram/TikTok return SCHEDULE_UNSUPPORTED). "
            "Sets status to 'published' on success (same as publish_reel) and stores scheduled_at."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "scheduled_at": {
                    "type": "string",
                    "description": "Required future ISO-8601 timestamp with timezone offset (e.g. '2026-12-27T14:00:00+02:00' or '2026-12-27T12:00:00Z').",
                },
                "platforms": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["youtube", "facebook", "instagram", "tiktok"]},
                    "description": "Optional list of platforms (YouTube and Facebook support native scheduling; Instagram and TikTok return SCHEDULE_UNSUPPORTED).",
                },
                "force": {"type": "boolean", "description": "Re-schedule even if a URL already exists"},
                "async": {"type": "boolean", "description": "Run asynchronously via queue (default true)"},
                "expected_channel_id": {"type": "string", "description": "Optional safety assertion confirming the reel belongs to this channel_id."},
            },
            "required": ["reel_id", "scheduled_at"],
        },
    },
    {
        "name": "get_3d_guide",
        "description": "Return the full guide for the 3D Creations Lane: Sculta-Pipe modeling workflow & example, paper-collage-3d palette, camera presets, two-tier Three.js/Blender policy, endpoints, and error codes.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_3d_assets",
        "description": "List all manifest-backed and legacy flat 3D assets under libraries/models/, plus Blender availability, paper-collage-3d palette, and camera presets.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "register_3d_asset",
        "description": "Register or update a manifest-backed 3D asset folder under libraries/models/<slug>/ (with .glb, optional .blend, source .sculta/.py, preview.png, and manifest.json).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string"},
                "name": {"type": "string"},
                "glb_path": {"type": "string"},
                "blend_path": {"type": "string"},
                "source_path": {"type": "string"},
                "preview_path": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "dimensions": {"type": "object"},
                "palette": {"type": "object"},
                "default_style": {"type": "string", "enum": ["paper-collage-3d", "raw"]},
            },
            "required": ["slug"],
        },
    },
    {
        "name": "validate_3d_spec",
        "description": "Validate a 3D creations lane render spec (engine, blender_engine, style, camera_preset, output_mode, fps, model) without rendering.",
        "inputSchema": {"type": "object", "properties": {"spec": {"type": "object"}}, "required": ["spec"]},
    },
    {
        "name": "build_sculta_model",
        "description": "Compile Sculta-Pipe 3D code via the native sculta CLI into .glb + preview.png (with --critique lint) and register the manifest under libraries/models/<slug>/.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "Sculta-Pipe source code (Z-up, watertight, meters)."},
                "slug": {"type": "string", "description": "Asset slug for libraries/models/<slug>/."},
                "name": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "view": {"type": "string", "enum": ["quad", "front", "back", "right", "left", "top", "iso"], "default": "iso"},
                "size": {"type": "integer", "default": 512},
                "strict": {"type": "boolean", "default": True},
                "register": {"type": "boolean", "default": True},
            },
            "required": ["code", "slug"],
        },
    },
    {
        "name": "render_3d_scene",
        "description": "Render a 3D scene via fast Three.js chrome_lane (default) or hero Blender 5.x on the gpu lane (60fps default, paper-collage-3d style). Supports model, multi-object objects[], inline sculta_code, custom camera_keyframes[], object_anim[] (location/rotation/scale/spin/explode), and full custom blender_script (bpy). Async by default returning job_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Asset slug in libraries/models/ or absolute path to .glb/.blend."},
                "objects": {"type": "array", "items": {"type": "object"}, "description": "Multi-object scene composition (engine='blender'): [{model, name?, location?, rotation?, scale?}]."},
                "sculta_code": {"type": "string", "description": "Optional inline Sculta-Pipe code compiled to .glb before rendering."},
                "sculta_slug": {"type": "string"},
                "engine": {"type": "string", "enum": ["three", "blender"], "default": "three"},
                "blender_engine": {"type": "string", "enum": ["eevee", "cycles"], "default": "eevee"},
                "style": {"type": "string", "enum": ["paper-collage-3d", "raw", "none"], "default": "paper-collage-3d"},
                "camera_preset": {"type": "string", "enum": ["turntable", "orbit", "push-in", "cutaway-reveal"], "default": "turntable"},
                "camera_keyframes": {"type": "array", "items": {"type": "object"}, "description": "Custom camera keyframes (engine='blender'): [{t:0..1 | frame, location:[x,y,z], target:[x,y,z], lens?}]."},
                "object_anim": {"type": "array", "items": {"type": "object"}, "description": "Object/part animation (engine='blender'): [{part?, action:'location'|'rotation'|'scale'|'spin'|'explode', t?, value?, axis?, turns?, factor?}]."},
                "blender_script": {"type": "string", "description": "Full custom Python bpy script executed inside Blender 5.x (engine='blender')."},
                "output_mode": {"type": "string", "enum": ["overlay", "broll"], "default": "overlay"},
                "format": {"type": "string", "enum": ["reel", "long"], "default": "reel"},
                "fps": {"type": "integer", "default": 60},
                "duration_sec": {"type": "number", "default": 3.0},
                "samples": {"type": "integer"},
                "reel_id": {"type": "string"},
                "output_name": {"type": "string"},
                "out_path": {"type": "string"},
                "wait": {"type": "boolean", "default": False},
                "background": {
                    "type": "object",
                    "description": "Background control: mode (transparent|solid|gradient|newsprint|image_asset|hdri_asset), color, color_end, gradient_direction, texture_asset_id, environment_strength, grain (default 0.0), vignette (default 0.0).",
                    "properties": {
                        "mode": {"type": "string", "enum": ["transparent", "solid", "gradient", "newsprint", "image_asset", "hdri_asset"]},
                        "color": {"type": "string"},
                        "color_end": {"type": "string"},
                        "gradient_direction": {"type": "string", "enum": ["vertical", "horizontal", "radial"], "default": "vertical"},
                        "texture_asset_id": {"type": ["string", "null"], "default": None},
                        "environment_strength": {"type": "number", "minimum": 0, "maximum": 10},
                        "grain": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0},
                        "vignette": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0},
                    },
                    "additionalProperties": False,
                },
                "ground": {
                    "type": "object",
                    "description": "Ground plane & shadow catcher: enabled, mode (none|shadow_catcher|paper_plane|surface), color, offset_z, roughness, shadow_strength, shadow_softness, contact_shadow_strength.",
                    "properties": {
                        "enabled": {"type": "boolean", "default": True},
                        "mode": {"type": "string", "enum": ["none", "shadow_catcher", "paper_plane", "surface"]},
                        "color": {"type": "string"},
                        "offset_z": {"type": "number", "minimum": -5, "maximum": 5, "default": 0.0},
                        "roughness": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.92},
                        "shadow_strength": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.45},
                        "shadow_softness": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.6},
                        "contact_shadow_strength": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0},
                    },
                    "additionalProperties": False,
                },
                "materials": {
                    "type": "object",
                    "description": "Material control: keep_original (default true — never silently recolor GLB), override_palette (default false), overrides[] per part/material name, global roughness/texture_asset_id/repeat/offset/bump_strength.",
                    "properties": {
                        "keep_original": {"type": "boolean", "default": True},
                        "override_palette": {"type": "boolean", "default": False},
                        "overrides": {"type": "array", "items": {"type": "object"}},
                        "newsprint": {"type": "string"},
                        "ink": {"type": "string"},
                        "halftone_gray": {"type": "string"},
                        "hot_red": {"type": "string"},
                        "mustard": {"type": "string"},
                        "roughness": {"type": "number", "minimum": 0, "maximum": 1},
                        "texture_asset_id": {"type": ["string", "null"], "default": None},
                        "texture_scale": {"type": "number", "minimum": 0.05, "maximum": 20, "default": 1.0},
                        "repeat": {"type": "array", "items": {"type": "number"}},
                        "offset": {"type": "array", "items": {"type": "number"}},
                        "bump_strength": {"type": "number", "minimum": 0, "maximum": 2, "default": 0.0},
                    },
                    "additionalProperties": False,
                },
                "lighting": {
                    "type": "object",
                    "description": "Lighting control: preset (neutral|paper_collage_key|soft_archival|dramatic_side|flat_doc), structured key/fill/rim ({enabled, type, position, direction, intensity, color, shadow, shadow_softness}), ambient ({intensity, color}), environment_intensity.",
                    "properties": {
                        "preset": {"type": "string", "enum": ["neutral", "paper_collage_key", "soft_archival", "dramatic_side", "flat_doc"]},
                        "key_angle_deg": {"type": "number", "minimum": -180, "maximum": 180, "default": 35},
                        "key_strength": {"type": "number", "minimum": 0, "maximum": 10, "default": 1.0},
                        "fill_strength": {"type": "number", "minimum": 0, "maximum": 10},
                        "ambient_strength": {"type": "number", "minimum": 0, "maximum": 10},
                        "environment_intensity": {"type": "number", "minimum": 0, "maximum": 10},
                        "key": {"type": "object"},
                        "fill": {"type": "object"},
                        "ambient": {"type": "object"},
                        "rim": {"type": "object"},
                    },
                    "additionalProperties": False,
                },
                "ink_edges": {
                    "type": "object",
                    "description": "Freestyle/edge outline control: {enabled, thickness_px, color}.",
                    "properties": {
                        "enabled": {"type": "boolean"},
                        "thickness_px": {"type": "number", "minimum": 0, "maximum": 20, "default": 2.0},
                        "color": {"type": "string", "default": "#1A1816"},
                    },
                    "additionalProperties": False,
                },
                "post": {
                    "type": "object",
                    "description": "Explicit opt-in post effects (default 0.0): {grain, vignette}.",
                    "properties": {
                        "grain": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0},
                        "vignette": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.0},
                    },
                    "additionalProperties": False,
                },
                "camera": {
                    "type": "object",
                    "description": "Camera framing & orbit params: preset, start_angle_deg, end_angle_deg, radius, distance_scale, height, target [x,y,z], focal_length_mm, fov_deg, easing (linear|ease_in_out|bezier), fit_margin.",
                    "properties": {
                        "preset": {"type": "string", "enum": ["turntable", "orbit", "push-in", "cutaway-reveal"]},
                        "start_angle_deg": {"type": "number", "minimum": -720, "maximum": 720},
                        "end_angle_deg": {"type": "number", "minimum": -720, "maximum": 720},
                        "radius": {"type": "number", "minimum": 0.1, "maximum": 50},
                        "distance_scale": {"type": "number", "minimum": 0.15, "maximum": 5.0, "default": 1.0},
                        "height": {"type": "number", "minimum": -10, "maximum": 10},
                        "target": {"type": "array", "items": {"type": "number"}},
                        "focal_length_mm": {"type": "number", "minimum": 12, "maximum": 200, "default": 50},
                        "fov_deg": {"type": "number", "minimum": 5, "maximum": 120},
                        "easing": {"type": "string", "enum": ["linear", "ease_in_out", "bezier"]},
                        "fit_margin": {"type": "number", "minimum": 0, "maximum": 1.5},
                    },
                    "additionalProperties": False,
                },
            },
        },
    },
    {
        "name": "get_handwriting_guide",
        "description": "Return the full guide for the Unified Deterministic Handwriting Lane: dependency status (Pillow+raqm, fontTools, numpy, ffmpeg/libvpx-vp9), channel presets (taaraf red, purificationjurney gold, doodle_twist, plain), installed Arabic/Latin fonts, registered hand cutouts, upload path, endpoints, error codes, and known v1 limits.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_handwriting_hands",
        "description": "List all calibrated transparent PNG/WebP hand cutout assets registered under libraries/handwriting/hands/.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "upload_handwriting_hand",
        "description": "Upload and register a calibrated transparent PNG/WebP hand+pen cutout asset under libraries/handwriting/hands/<slug>/. Validates alpha transparency and tip coordinates. Accepts data_base64 or server file_path.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Hand asset slug (e.g. 'hand-cutout-final' or 'default')."},
                "data_base64": {"type": "string", "description": "Base64-encoded PNG or WebP image bytes (data URI prefix allowed)."},
                "file_path": {"type": "string", "description": "Alternative local path on the server."},
                "filename": {"type": "string", "description": "Original filename (e.g. 'hand-cutout-final.webp')."},
                "name": {"type": "string", "description": "Optional human-readable display name."},
                "tip_x": {"type": "number", "description": "Pen tip X coordinate in source image pixels (default 252)."},
                "tip_y": {"type": "number", "description": "Pen tip Y coordinate in source image pixels (default 343)."},
                "tip": {"type": "array", "items": {"type": "number"}, "description": "Alternative [x, y] pen tip coordinates."},
                "scale": {"type": "number", "description": "Hand scale factor (default 0.40)."},
                "rotate": {"type": "number", "description": "Hand rotation in degrees around tip (default -18.0)."},
                "set_default": {"type": "boolean", "default": False, "description": "Mark this hand asset as the server default."},
            },
            "required": ["slug"],
        },
    },
    {
        "name": "validate_handwriting_spec",
        "description": "Zero-render preflight validation of a handwriting spec (fonts/glyph coverage with exact codepoints, raqm shaping, layout fit, timing count/match/overlap, hand asset, audio). Returns {ok, errors, warnings, resolved}.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "spec": {"type": "object", "description": "Handwriting render specification object."},
            },
            "required": ["spec"],
        },
    },
    {
        "name": "preview_handwriting",
        "description": "Render a fast deterministic contact-sheet preview (zero video encoding, read-only on reels) for a handwriting spec. Returns contact_sheet_url, meta_url, timing_source, words[], and warnings[].",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Verified text to render (Arabic with tashkeel/hamzat al-wasl, English, digits, mixed, \\n for line breaks)."},
                "words": {"type": "array", "items": {"type": "object"}, "description": "Explicit voice-aligned per-word timings [{word, start, end}]. Must match text words in order without overlap."},
                "timing_source": {"type": "string", "enum": ["auto", "voice", "simulated"], "default": "auto", "description": "Honest timing label recorded in meta.json ('simulated' for test timings)."},
                "preset": {"type": "string", "enum": ["taaraf", "purificationjurney", "purification", "purification_green", "doodle_twist", "plain"]},
                "ink": {"type": "string", "description": "Explicit #rrggbb ink colour override."},
                "background": {"type": "string", "description": "Preview background #rrggbb or 'transparent' (overlay is always transparent)."},
                "dots": {"type": "string", "description": "Preview dot-grid #rrggbb or 'none'."},
                "canvas": {"type": "string", "default": "1080x1920", "description": "Canvas WxH (default 1080x1920; defaults to reel format when reel_id is given)."},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "font_size": {"type": "integer", "default": 105},
                "margin": {"type": "number", "default": 70},
                "fonts": {"type": "array", "items": {"type": "string"}, "description": "Ordered font chain (filenames or absolute paths); first covering font per run wins."},
                "hand": {"type": "string", "description": "Registered hand slug or path (defaults to registered default hand)."},
                "no_hand": {"type": "boolean", "default": False},
                "hand_tip": {"type": "string", "description": "Pen tip override 'x,y'."},
                "hand_scale": {"type": "number"},
                "hand_rotate": {"type": "number"},
                "hand_tint": {"type": "string", "enum": ["none", "warm", "paper", "grey"], "description": "Duotone/grayscale tint on the hand cutout (default 'warm' for taaraf preset, 'none' elsewhere)."},
                "fps": {"type": "integer", "default": 30},
                "duration": {"type": "number"},
                "brush_radius": {"type": "number"},
                "auto_speed": {"type": "number", "default": 950.0},
                "allow_auto_timings": {"type": "boolean", "default": False},
                "sample_times": {"type": "array", "items": {"type": "number"}, "description": "Optional explicit timestamps (seconds) for the contact sheet."},
                "reel_id": {"type": "string", "description": "Optional reel slug for channel defaults / align_from_reel_vo (read-only)."},
                "align_from_reel_vo": {"type": "boolean", "default": False, "description": "Align verified text words to reel VO Whisper ASR timings (ASR supplies timing only, never display text)."},
                "channel_id": {"type": "string"},
            },
        },
    },
    {
        "name": "render_handwriting",
        "description": "Render deterministic handwriting transparent overlay (ProRes 4444 .mov default with native yuva444p10le alpha, optional VP9-alpha .webm requiring '-c:v libvpx-vp9' to decode alpha, optional PNG frames) plus separate composited preview .mp4 (with optional voice audio), contact sheet, and meta.json. Works standalone or attached to reel_id + scene_id (writes into overlays/ and work/overlays/). Queued on the render lane unless wait=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Verified text to render (Arabic with tashkeel/hamzat al-wasl, English, digits, mixed, \\n for line breaks)."},
                "words": {"type": "array", "items": {"type": "object"}, "description": "Explicit voice-aligned per-word timings [{word, start, end}]. Must match text words in order without overlap."},
                "timing_source": {"type": "string", "enum": ["auto", "voice", "simulated"], "default": "auto"},
                "preset": {"type": "string", "enum": ["taaraf", "purificationjurney", "purification", "purification_green", "doodle_twist", "plain"]},
                "ink": {"type": "string", "description": "Explicit #rrggbb ink colour override."},
                "background": {"type": "string", "description": "Preview background #rrggbb or 'transparent' (overlay is always transparent)."},
                "dots": {"type": "string", "description": "Preview dot-grid #rrggbb or 'none'."},
                "canvas": {"type": "string", "default": "1080x1920"},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "font_size": {"type": "integer", "default": 105},
                "margin": {"type": "number", "default": 70},
                "fonts": {"type": "array", "items": {"type": "string"}},
                "hand": {"type": "string"},
                "no_hand": {"type": "boolean", "default": False},
                "hand_tip": {"type": "string"},
                "hand_scale": {"type": "number"},
                "hand_rotate": {"type": "number"},
                "hand_tint": {"type": "string", "enum": ["none", "warm", "paper", "grey"], "description": "Duotone/grayscale tint on the hand cutout (default 'warm' for taaraf preset, 'none' elsewhere)."},
                "fps": {"type": "integer", "default": 30},
                "duration": {"type": "number"},
                "brush_radius": {"type": "number"},
                "auto_speed": {"type": "number", "default": 950.0},
                "allow_auto_timings": {"type": "boolean", "default": False},
                "audio": {"type": "string", "description": "Optional voice file path to mux into preview.mp4 (never altered or sped up)."},
                "include_audio": {"type": "boolean", "default": True, "description": "When reel_id has vo.*, mux VO into preview.mp4 unless false."},
                "align_from_reel_vo": {"type": "boolean", "default": False, "description": "Align verified text words to reel VO ASR timings (never replaces vocalized text with raw ASR)."},
                "overlay_format": {"type": "string", "enum": ["prores", "webm", "both", "none"], "default": "prores", "description": "Transparent overlay format: 'prores' (default, ProRes 4444 .mov native alpha everywhere), 'webm' (VP9 alpha_mode=1 — requires '-c:v libvpx-vp9' before '-i' when decoding in ffmpeg), 'both', or 'none'."},
                "export_frames": {"type": "boolean", "default": False, "description": "Also export lossless transparent RGBA PNG sequence."},
                "render_preview_mp4": {"type": "boolean", "default": True},
                "render_contact_sheet": {"type": "boolean", "default": True},
                "sample_times": {"type": "array", "items": {"type": "number"}},
                "reel_id": {"type": "string", "description": "Optional reel slug to attach overlays/ + work/overlays/ assets to."},
                "scene_id": {"type": "string", "description": "Scene basename when reel_id is provided (writes overlays/<scene_id>.webm)."},
                "output_name": {"type": "string"},
                "channel_id": {"type": "string"},
                "wait": {"type": "boolean", "default": False, "description": "If true, wait for render completion synchronously; otherwise returns job_id on the render lane."},
            },
        },
    },
    {
        "name": "montage_list_jobs",
        "description": "List raw-takes montage jobs visible to this key (scoped keys see only jobs matching their allowed channels). Optional channel_id filter.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {"type": "string", "description": "Optional channel ID filter."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "montage_get_job",
        "description": "Get full metadata, metrics, proxy_approved state, and file_urls for one montage job (GET /montage/api/jobs/{job_id}).",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "description": "Montage job ID (e.g. mt_0a82d4cc1c96)."}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "montage_get_status",
        "description": "Get lightweight montage job status, approval state, metrics, and active/recent render queue jobs (GET /montage/api/jobs/{job_id}/status).",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "description": "Montage job ID (e.g. mt_0a82d4cc1c96)."}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "montage_get_analysis",
        "description": "Read the analyzed takes, speech bursts, silence intervals, and word/segment timestamps for a montage job (GET /montage/api/jobs/{job_id}/analysis).",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "description": "Montage job ID."}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "montage_get_edl",
        "description": "Read the current validated EDL JSON and revision/approval metadata for a montage job (GET /montage/api/jobs/{job_id}/edl).",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "description": "Montage job ID."}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "montage_update_edl",
        "description": "Validate and save a new EDL revision for a montage job (PUT /montage/api/jobs/{job_id}/edl). Idempotent if unchanged; any EDL change clears previous proxy approval.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Montage job ID."},
                "edl": {"type": "object", "description": "Validated EDL JSON object referencing uploaded take IDs."},
            },
            "required": ["job_id", "edl"],
            "additionalProperties": False,
        },
    },
    {
        "name": "montage_render_proxy",
        "description": "Enqueue a dual-aspect (9:16 and 16:9) proxy preview render for the current EDL revision on the render lane (POST /montage/api/jobs/{job_id}/proxy).",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "description": "Montage job ID."}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "montage_render_final",
        "description": "Enqueue a dual-aspect (9:16 and 16:9) final render plus SRT/VTT/ASS sidecars (POST /montage/api/jobs/{job_id}/render). Requires owner proxy approval for the current edl_revision (otherwise fails with PROXY_APPROVAL_REQUIRED).",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "description": "Montage job ID."}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_channels",
        "description": "List all configured Studio channels, languages, audience summaries, enabled publishing platforms (On/Off), and YouTube auth lock status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_channel",
        "description": "Get full creative profile, brand rules, BGM style rule, enabled platforms, and YouTube auth status for one Studio channel.",
        "inputSchema": {
            "type": "object",
            "properties": {"channel_id": {"type": "string", "description": "Studio channel slug/ID."}},
            "required": ["channel_id"],
        },
    },
    {
        "name": "sync_youtube_stats",
        "description": "Sync YouTube video stats (views/likes/comments) and 28-day YouTube Analytics summary (when yt-analytics.readonly scope is authorized) for a channel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {"type": "string", "description": "Studio channel slug/ID."},
                "days": {"type": "integer", "description": "Analytics window in days (default 28, max 365)."},
            },
            "required": ["channel_id"],
        },
    },
    {
        "name": "reset_reel",
        "description": (
            "Reset a reel back to script + VO, keeping packaging fields, archiving removed assets, "
            "cancelling active jobs, re-normalizing VO to 0.15s lead silence, and returning to draft. "
            "Without confirm=true, returns a dry-run manifest without mutating anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "keep": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["script", "vo", "cover_prompt", "thumb_prompt"]},
                    "description": "Explicit allow-list of files to keep (default: ['script', 'vo'])",
                },
                "archive": {"type": "boolean", "description": "Archive removed assets under .trash/{reset_id} (default true)"},
                "confirm": {"type": "boolean", "description": "Must be true to execute; false/omitted returns a dry-run manifest"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "restore_reel",
        "description": "Restore a reel (or specific files via `files`) from an archived reset snapshot (.trash/{reset_id}).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "reset_id": {"type": "string"},
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of archived relative paths (e.g. ['reel/thumb_prompt.txt']) to copy back without overwriting the rest of the reel or deleting the archive.",
                },
            },
            "required": ["reel_id", "reset_id"],
        },
    },
    {
        "name": "list_reset_files",
        "description": "List all files inside an archived reset snapshot (.trash/{reset_id}) without restoring.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "reset_id": {"type": "string"},
            },
            "required": ["reel_id", "reset_id"],
        },
    },
    {
        "name": "read_reset_file",
        "description": "Read a single archived file from a reset snapshot (.trash/{reset_id}) without restoring.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "reset_id": {"type": "string"},
                "path": {"type": "string", "description": "Relative path inside the snapshot (e.g. 'reel/thumb_prompt.txt')"},
            },
            "required": ["reel_id", "reset_id", "path"],
        },
    },
    {
        "name": "review_reel",
        "description": (
            "Run the deterministic pre-render review (0 tokens) on a reel. Returns a structured verdict "
            "(ok or needs_changes) and checks. Read-only; never modifies the reel."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reel_id": {"type": "string"},
                "strict": {"type": "boolean"},
            },
            "required": ["reel_id"],
        },
    },
    {
        "name": "get_queue",
        "description": "Inspect the background render and Flow image queue (running, queued, and recent jobs).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "cancel_job",
        "description": "Cancel a queued or currently running job in the render or Flow image queue.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
        },
    },
]


def _build_library_dependency_index(
    kind_filter: str = "",
    id_filter: str = "",
    scoped_channel_id: Optional[str] = None,
) -> dict:
    import reels_routes as _rr
    kf = str(kind_filter or "").strip().lower()
    valid_kinds = {
        "",
        "custom_snippet",
        "builtin_snippet",
        "snippet",
        "motion_style",
        "custom_motion_template",
        "effectcraft_template",
        "chrome_overlay",
        "motion_brick",
    }
    if kf not in valid_kinds:
        raise ValueError(
            f"INVALID_LIBRARY_KIND: unknown kind {kind_filter!r}. "
            f"Allowed: {', '.join(sorted(k for k in valid_kinds if k))}."
        )
    idf = str(id_filter or "").strip()
    refs: dict = {
        "motion_style": {},
        "custom_motion_template": {},
        "snippet": {},
        "effectcraft_template": {},
        "chrome_overlay": {},
        "motion_brick": {},
    }

    _CHROME_PREFIXES = ("pixi-", "three-", "ogl-", "lottie-", "particles-")

    def _overlay_bucket(tpl: str, renderer: str = "") -> str:
        ren = str(renderer or "").strip().lower()
        t = str(tpl or "").strip().lower()
        if ren in ("chrome", "chrome-lane", "webgl") or t.startswith(_CHROME_PREFIXES):
            return "chrome_overlay"
        return "effectcraft_template"

    def _add(bucket: str, item_id: str, slug: str, status: str) -> None:
        if not item_id:
            return
        if idf and item_id != idf:
            return
        entry = refs[bucket].setdefault(item_id, [])
        if not any(x["reel_id"] == slug for x in entry):
            entry.append({"reel_id": slug, "status": status})

    def _load_scene_overlay_map(meta: dict) -> dict:
        mapping: dict = {}
        for sc in (meta.get("scenes") or []):
            if not isinstance(sc, dict):
                continue
            ov = sc.get("overlay")
            if not isinstance(ov, dict):
                continue
            otpl = str(ov.get("template") or "").strip().lower()
            oren = str(ov.get("renderer") or "").strip().lower()
            oasset = str(ov.get("asset") or "").strip().lower().lstrip("./")
            if oasset:
                mapping[oasset] = (otpl, oren)
                mapping[os.path.basename(oasset)] = (otpl, oren)
        return mapping

    reels_base = _rr.REELS_BASE
    meta_by_slug: dict = {}
    if os.path.isdir(reels_base):
        for slug in sorted(os.listdir(reels_base)):
            rdir = os.path.join(reels_base, slug)
            if not os.path.isdir(rdir):
                continue
            meta = {}
            meta_p = os.path.join(rdir, "metadata.json")
            if os.path.isfile(meta_p):
                try:
                    meta = json.load(open(meta_p, encoding="utf-8"))
                except Exception:
                    meta = {}
            meta_by_slug[slug] = meta
            if scoped_channel_id:
                rcid = str(meta.get("channel_id") or "").strip().lower()
                if rcid and rcid != scoped_channel_id:
                    continue
                if not rcid and scoped_channel_id != "taaraf":
                    continue
            status = str(meta.get("status") or "")
            asset_to_ov = _load_scene_overlay_map(meta)
            for sc in (meta.get("scenes") or []):
                if not isinstance(sc, dict):
                    continue
                ov = sc.get("overlay")
                if not isinstance(ov, dict):
                    continue
                otpl = str(ov.get("template") or "").strip().lower()
                oren = str(ov.get("renderer") or "").strip().lower()
                if otpl:
                    _add(_overlay_bucket(otpl, oren), otpl, slug, status)
            mp_p = os.path.join(rdir, "motion_plan.json")
            if os.path.isfile(mp_p):
                try:
                    mp = json.load(open(mp_p, encoding="utf-8"))
                    st = str(mp.get("style") or "").strip().lower()
                    if st and st != "custom":
                        _add("motion_style", st, slug, status)
                    for b in (mp.get("beats") or []):
                        if isinstance(b, dict):
                            tpl = str(b.get("template") or "").strip().lower()
                            if tpl:
                                bucket = "custom_motion_template" if st == "custom" else "motion_brick"
                                _add(bucket, tpl, slug, status)
                    for ov in (mp.get("overlays") or []):
                        if isinstance(ov, dict):
                            raw_asset = str(ov.get("asset") or "").strip().lower().lstrip("./")
                            asset_name = os.path.basename(raw_asset) if raw_asset else ""
                            mapped_tpl, mapped_ren = asset_to_ov.get(raw_asset) or asset_to_ov.get(asset_name) or ("", "")
                            otpl = str(
                                ov.get("template")
                                or ov.get("template_id")
                                or ov.get("source_template")
                                or ov.get("overlay_template")
                                or ov.get("id")
                                or mapped_tpl
                                or ""
                            ).strip().lower()
                            oren = str(ov.get("renderer") or mapped_ren or "").strip().lower()
                            bucket = _overlay_bucket(otpl, oren)
                            if otpl:
                                _add(bucket, otpl, slug, status)
                            if asset_name:
                                _add(bucket, f"asset:{asset_name}", slug, status)
                                stem = os.path.splitext(asset_name)[0].strip()
                                if stem and stem != otpl:
                                    _add(bucket, stem, slug, status)
                except Exception:
                    pass

    proj_base = _rr.VIEDIT_PROJECTS_DIR
    if os.path.isdir(proj_base):
        for slug in sorted(os.listdir(proj_base)):
            ep_p = os.path.join(proj_base, slug, "work", "edit_plan.json")
            if not os.path.isfile(ep_p):
                continue
            meta = meta_by_slug.get(slug)
            if meta is None:
                meta = {}
                meta_p = os.path.join(reels_base, slug, "metadata.json")
                if os.path.isfile(meta_p):
                    try:
                        meta = json.load(open(meta_p, encoding="utf-8"))
                    except Exception:
                        meta = {}
            if scoped_channel_id:
                rcid = str(meta.get("channel_id") or "").strip().lower()
                if rcid and rcid != scoped_channel_id:
                    continue
                if not rcid and scoped_channel_id != "taaraf":
                    continue
            status = str(meta.get("status") or "")
            asset_to_ov = _load_scene_overlay_map(meta)
            try:
                ep = json.load(open(ep_p, encoding="utf-8"))
                for sn in (ep.get("snippets") or []):
                    if isinstance(sn, dict):
                        sid = str(sn.get("snippetId") or sn.get("id") or "").strip()
                        if sid:
                            _add("snippet", sid, slug, status)
                for mo in (ep.get("motionOverlays") or []):
                    if isinstance(mo, dict):
                        mt = str(mo.get("template") or "").strip().lower()
                        if mt:
                            _add("motion_brick", mt, slug, status)
                for br in (ep.get("brolls") or []):
                    if isinstance(br, dict):
                        raw_asset = str(br.get("asset") or "").strip().lower().lstrip("./")
                        asset_name = os.path.basename(raw_asset) if raw_asset else ""
                        mapped_tpl, mapped_ren = asset_to_ov.get(raw_asset) or asset_to_ov.get(asset_name) or ("", "")
                        bt = str(br.get("overlayTemplate") or br.get("template") or mapped_tpl or "").strip().lower()
                        bren = str(br.get("renderer") or mapped_ren or "").strip().lower()
                        if bt:
                            _add(_overlay_bucket(bt, bren), bt, slug, status)
            except Exception:
                pass

    if kf in ("custom_snippet", "builtin_snippet", "snippet"):
        _custom_list = snippet_catalog.list_custom_snippets(include_archived=True).get("snippets") or []
        custom_ids = {
            str(s.get("id") or "").strip()
            for s in _custom_list
            if isinstance(s, dict) and str(s.get("id") or "").strip()
        }
        builtin_ids = set(getattr(snippet_catalog, "_BUILTIN_IDS", set()) or set())
        if kf == "custom_snippet":
            pool = custom_ids
            filtered_deps = {k: v for k, v in refs["snippet"].items() if k in custom_ids}
        elif kf == "builtin_snippet":
            pool = builtin_ids
            filtered_deps = {k: v for k, v in refs["snippet"].items() if k in builtin_ids}
        else:
            pool = custom_ids | builtin_ids
            filtered_deps = refs["snippet"]
        out: dict = {"kind": kf, "dependencies": filtered_deps}
        if idf:
            out["id"] = idf
            out["known_id"] = (idf in filtered_deps) or (idf in pool)
        return out
    if kf in ("motion_style", "custom_motion_template", "effectcraft_template", "chrome_overlay", "motion_brick"):
        out = {"kind": kf, "dependencies": refs[kf]}
        if idf:
            known = idf in refs[kf]
            if not known:
                try:
                    if kf == "motion_style":
                        known = idf.lower() in {k.lower() for k in motion_lane_renderer.MOTION_STYLES.keys()}
                    elif kf == "custom_motion_template":
                        cmts = motion_lane_renderer.list_custom_motion_templates(include_archived=True).get("templates") or []
                        known = idf.lower() in {
                            str(t.get("id") or t.get("name") or "").strip().lower()
                            for t in cmts if isinstance(t, dict)
                        }
                    elif kf == "motion_brick":
                        import reels_capabilities as _rc
                        ms = _rc.SERVER_CAPABILITIES.get("motion_snippets") or []
                        brick_pool = {
                            str(m.get("template") or "").strip().lower()
                            for m in ms if isinstance(m, dict)
                        }
                        for _style_spec in motion_lane_renderer.MOTION_STYLES.values():
                            for _tpl in (_style_spec.get("templates") or []):
                                brick_pool.add(str(_tpl).strip().lower())
                        known = idf.lower() in brick_pool
                    elif kf in ("effectcraft_template", "chrome_overlay"):
                        import reels_capabilities as _rc
                        ol = _rc.SERVER_CAPABILITIES.get("effectcraft_overlay") or {}
                        pool = {
                            str(x).strip().lower()
                            for x in (
                                (ol.get("reusable_templates") or [])
                                if kf == "effectcraft_template"
                                else (ol.get("chrome_templates") or [])
                            )
                        }
                        known = idf.lower() in pool
                except Exception:
                    pass
            out["id"] = idf
            out["known_id"] = known
        return out
    result: dict = {"dependencies": refs}
    if idf:
        matched_kinds = sorted(b for b, entries in refs.items() if idf in entries)
        result["id"] = idf
        result["matched_kinds"] = matched_kinds
        result["hint"] = (
            "Pass 'kind' (e.g. custom_snippet, builtin_snippet, custom_motion_template, "
            "motion_style, motion_brick, effectcraft_template, chrome_overlay) to compute known_id."
        )
    return result


_OVERRIDE_ARCHIVE_KINDS = ("builtin_snippet", "effectcraft_template", "chrome_overlay", "motion_brick")


def _archive_library_item_sync(kind: str, item_id: str, reason: str = "") -> dict:
    k = str(kind or "").strip().lower()
    iid = str(item_id or "").strip()
    if k == "custom_snippet":
        return snippet_catalog.archive_custom_snippet(iid, reason=reason)
    if k == "custom_motion_template":
        return motion_lane_renderer.archive_custom_motion_template(iid, reason=reason)
    if k == "motion_style":
        return motion_lane_renderer.archive_motion_style(iid, reason=reason)
    if k in _OVERRIDE_ARCHIVE_KINDS:
        return snippet_catalog.archive_override_item(k, iid, reason=reason)
    raise ValueError(
        f"Invalid kind {kind!r}. Must be one of: custom_snippet, builtin_snippet, custom_motion_template, motion_style, effectcraft_template, chrome_overlay, motion_brick."
    )


def _restore_library_item_sync(kind: str, item_id: str) -> dict:
    k = str(kind or "").strip().lower()
    iid = str(item_id or "").strip()
    if k == "custom_snippet":
        return snippet_catalog.restore_custom_snippet(iid)
    if k == "custom_motion_template":
        return motion_lane_renderer.restore_custom_motion_template(iid)
    if k == "motion_style":
        return motion_lane_renderer.restore_motion_style(iid)
    if k in _OVERRIDE_ARCHIVE_KINDS:
        return snippet_catalog.restore_override_item(k, iid)
    raise ValueError(
        f"Invalid kind {kind!r}. Must be one of: custom_snippet, builtin_snippet, custom_motion_template, motion_style, effectcraft_template, chrome_overlay, motion_brick."
    )


def _save_edit_plan_obj(slug: str, plan_obj: dict) -> dict:
    import reels_routes as _rr
    _rr._assert_reel_unlocked(slug)
    archived_err = _rr._plan_archived_snippets_error(plan_obj)
    if archived_err:
        raise ValueError(archived_err["error"])
    VIEDIT_PROJECTS_DIR = _rr.VIEDIT_PROJECTS_DIR
    _ensure_brolls_symlink = _rr._ensure_brolls_symlink
    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    work_dir = os.path.join(proj_dir, "work")
    _ensure_brolls_symlink(proj_dir)
    vo_bgm_file = os.path.join(work_dir, "brolls", "vo_bgm.wav")
    if os.path.isfile(vo_bgm_file) and os.path.getsize(vo_bgm_file) > 0:
        if not isinstance(plan_obj.get("audioTrack"), dict):
            plan_obj["audioTrack"] = {}
        plan_obj["audioTrack"]["asset"] = "brolls/vo_bgm.wav"

    plan_path = os.path.join(work_dir, "edit_plan.json")
    if os.path.isfile(plan_path):
        shutil.copy2(plan_path, os.path.join(work_dir, "edit_plan.prev.json"))
    with open(plan_path, "w", encoding="utf-8") as f:
        json.dump(plan_obj, f, ensure_ascii=False, indent=2)
    return {
        "status": "saved",
        "reel_id": slug,
        "path": plan_path,
        "render_endpoint": f"/reels/api/{slug}/render",
    }


def _mcp_create_reel(
    args: dict,
    header_editor: Optional[str] = None,
    header_channel: Optional[str] = None,
    scoped_channel_id: Optional[str] = None,
) -> dict:
    import reels_routes as _rr
    VOICE_EXTS = _rr.VOICE_EXTS
    _find_asset = _rr._find_asset
    _load_meta = _rr._load_meta
    _normalize_background_source = _rr._normalize_background_source
    _normalize_format = _rr._normalize_format
    _reel_dir = _rr._reel_dir
    _sanitize_reel_id = _rr._sanitize_reel_id
    _save_meta = _rr._save_meta
    _sync_vo_to_viedit = _rr._sync_vo_to_viedit
    """MCP counterpart of POST /reels/api/create (text/metadata only, no binary uploads)."""
    reel_id = str(args.get("reel_id") or "").strip()
    if not reel_id:
        raise ValueError("reel_id is required")
    slug = _rr._validate_reel_id(reel_id)
    rdir = _reel_dir(slug)
    force = bool(args.get("force", False))
    script_text = str(args.get("script_text") or "")
    cover_prompt = str(
        args.get("cover_prompt")
        or args.get("thumb_prompt")
        or args.get("post_prompt")
        or ""
    )

    # Validate BGM inputs BEFORE creating any draft directory (F-04 / F-06)
    validated_bgm_track = bgm_catalog.validate_bgm_track(args["bgm_track"]) if "bgm_track" in args else None
    validated_bgm_segments = bgm_catalog.validate_bgm_segments(args["bgm_segments"]) if "bgm_segments" in args else None

    if os.path.isdir(rdir):
        _rr._assert_reel_unlocked(slug)
    raw_editor = str(args.get("editor") or "").strip() or str(header_editor or "").strip()
    resolved_editor = _rr._normalize_editor(raw_editor)
    if not os.path.isdir(rdir) and not resolved_editor:
        raise ValueError(
            "editor is required when creating a new reel. Pass 'editor' (or X-Reel-Editor HTTP header) "
            "with your agent/client name (e.g. 'claude-code', 'gemini', 'codex', 'hermes')."
        )
    import channels as _ch
    raw_channel = str(args.get("channel_id") or "").strip().lower() or str(header_channel or "").strip().lower()
    if scoped_channel_id and raw_channel and raw_channel != scoped_channel_id:
        raise ValueError(
            f"CHANNEL_FORBIDDEN: Scoped key for '{scoped_channel_id}' cannot access channel '{raw_channel}'."
        )
    if os.path.isdir(rdir):
        existing_cid = str(_load_meta(slug).get("channel_id") or _ch.DEFAULT_CHANNEL_ID).strip().lower()
        if scoped_channel_id and existing_cid != scoped_channel_id:
            raise ValueError(
                f"CHANNEL_FORBIDDEN: Reel '{slug}' belongs to '{existing_cid}', not '{scoped_channel_id}'."
            )
        resolved_channel = existing_cid
    else:
        resolved_channel = raw_channel or (scoped_channel_id or "")
        if not resolved_channel:
            avail = [c["channel_id"] for c in _ch.list_channels()]
            raise ValueError(
                f"CHANNEL_REQUIRED: channel_id is required when creating a new reel. "
                f"Available channels: {avail}. Pass 'channel_id' or X-Reel-Channel header."
            )
        resolved_channel = _ch.sanitize_channel_id(resolved_channel)
        _ch.get_channel(resolved_channel)
    if os.path.isdir(rdir) and not force:
        cur_st = _load_meta(slug).get("status", "")
        if cur_st in ("published", "scheduled") and (script_text.strip() or cover_prompt.strip()):
            return {"error": f"Reel '{slug}' is already {cur_st}; pass force=true to overwrite script/cover prompt."}
    is_new_reel = not os.path.isdir(rdir)
    os.makedirs(rdir, exist_ok=True)

    if script_text.strip():
        with open(os.path.join(rdir, "script.txt"), "w", encoding="utf-8") as f:
            f.write(script_text)
    if cover_prompt.strip():
        with open(os.path.join(rdir, "cover_prompt.txt"), "w", encoding="utf-8") as f:
            f.write(cover_prompt)

    existing = _load_meta(slug)
    if is_new_reel or not existing.get("channel_id"):
        existing["channel_id"] = resolved_channel
    if resolved_editor:
        existing["editor"] = resolved_editor
    for key in ("title", "category", "description", "hashtags"):
        val = str(args.get(key) or "").strip()
        if val:
            existing[key] = val
    for pkey in (
        "template_id", "bgm_offset_sec", "cover_mode",
        "hook_line1", "hook_line2", "publish_platforms", "scheduled_at",
        "cover_prompt", "post_prompt", "bg_prompt", "art_style", "caption_style", "audience_tone",
    ):
        pval = args.get(pkey)
        if pval is not None and str(pval).strip() != "":
            existing[pkey] = str(pval).strip()
    if args.get("publish_mode") is not None and str(args.get("publish_mode")).strip() != "":
        import publish_all
        existing["publish_mode"] = publish_all.normalize_publish_mode(args.get("publish_mode"))
    if "bgm_track" in args:
        existing["bgm_track"] = validated_bgm_track
    if "bgm_segments" in args:
        existing["bgm_segments"] = validated_bgm_segments
    if args.get("format"):
        existing["format"] = _normalize_format(args.get("format"))
    if args.get("background_source") is not None:
        existing["background_source"] = _normalize_background_source(args.get("background_source"))
    if existing.get("status") not in ("published", "scheduled"):
        existing["status"] = ""  # recompute from assets

    saved = _save_meta(slug, existing)
    if is_new_reel:
        import web_push
        web_push.notify_reel_created(
            slug,
            title=saved.get("title", ""),
            editor=resolved_editor,
            fmt=saved.get("format", "reel"),
        )
    if ("bgm_track" in args or "bgm_offset_sec" in args or "bgm_segments" in args) and _find_asset(rdir, "vo", VOICE_EXTS):
        _sync_vo_to_viedit(slug)
    return {"status": "ok", "reel_id": slug, "page_url": f"/reels/{slug}", "reel": saved}


def _sniff_image_ext(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ""


def _decode_mcp_image(image_base64: str) -> Tuple[bytes, str]:
    text = str(image_base64 or "").strip()
    if text.startswith("data:"):
        try:
            header, text = text.split(",", 1)
        except ValueError:
            raise ValueError("Invalid data URI in image_base64")
        if ";base64" not in header.lower():
            raise ValueError("image_base64 data URI must be base64-encoded")
    text = "".join(text.split())
    if not text:
        raise ValueError("image_base64 is empty")
    estimated = (len(text) * 3) // 4
    if estimated > MAX_IMAGE_UPLOAD_BYTES:
        raise ValueError(f"Image exceeds the {MAX_IMAGE_UPLOAD_MB} MB limit")
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("image_base64 is not valid base64")
    if len(data) > MAX_IMAGE_UPLOAD_BYTES:
        raise ValueError(f"Image exceeds the {MAX_IMAGE_UPLOAD_MB} MB limit")
    ext = _sniff_image_ext(data)
    if not ext:
        raise ValueError("Unsupported image format; expected JPEG, PNG, or WebP")
    return data, ext


def _verify_mcp_api_key(provided_key: Optional[str]) -> None:
    expected = (os.environ.get("REELS_API_KEY") or "").strip()
    if not expected:
        raise PermissionError("Server REELS_API_KEY is not configured; privileged b-roll source is disabled.")
    candidate = str(provided_key or "").strip()
    if not candidate or not secrets.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8")):
        raise PermissionError("Valid api_key is required for file_path or url b-roll uploads.")


def _detect_media_ext(data: bytes, hint_ext: str = "") -> str:
    import reels_routes as _rr
    IMAGE_EXTS = _rr.IMAGE_EXTS
    VIDEO_EXTS = _rr.VIDEO_EXTS
    h = hint_ext.lower().strip()
    if h and not h.startswith("."):
        h = "." + h
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand == b"qt  ":
            return ".mov"
        return ".mp4"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return ".webm" if h == ".webm" else ".mkv"
    if h in IMAGE_EXTS or h in VIDEO_EXTS:
        return h
    raise ValueError("Unsupported media format; expected jpg/png/webp image or mp4/mov/webm/mkv video.")


def _mcp_upload_broll(
    slug: str,
    name: Optional[str] = None,
    ext_hint: Optional[str] = None,
    data_base64: Optional[str] = None,
    file_path: Optional[str] = None,
    url: Optional[str] = None,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    import reels_routes as _rr
    VIDEO_EXTS = _rr.VIDEO_EXTS
    VIEDIT_PROJECTS_DIR = _rr.VIEDIT_PROJECTS_DIR
    _ensure_brolls_symlink = _rr._ensure_brolls_symlink
    _probe_broll_meta = _rr._probe_broll_meta
    _reel_dir = _rr._reel_dir
    _rr._assert_reel_unlocked(slug)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise ValueError(f"Reel not found: {slug}")
    sources = [bool(data_base64), bool(file_path), bool(url)]
    if sum(sources) != 1:
        raise ValueError("Provide exactly one of: data_base64, file_path, or url.")

    max_bytes = int(os.environ.get("REELS_MAX_UPLOAD_MB", "500")) * 1024 * 1024
    raw_bytes: bytes = b""
    inferred_stem = ""
    inferred_ext = str(ext_hint or "").strip().lower()

    if data_base64:
        b64_str = str(data_base64).strip()
        if b64_str.startswith("data:") and ";base64," in b64_str:
            header, b64_str = b64_str.split(";base64,", 1)
            mime = header[5:].split(";")[0].strip().lower()
            mime_map = {
                "image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/webp": ".webp",
                "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm", "video/x-matroska": ".mkv",
            }
            if not inferred_ext and mime in mime_map:
                inferred_ext = mime_map[mime]
        raw_bytes = base64.b64decode(b64_str, validate=False)
        if len(raw_bytes) > max_bytes:
            raise ValueError(f"Uploaded b-roll exceeds max size ({max_bytes} bytes).")
    elif file_path:
        _verify_mcp_api_key(api_key)
        abs_path = os.path.realpath(str(file_path).strip())
        blocked_prefixes = ("/etc/", "/proc/", "/sys/", "/dev/", "/root/.ssh/")
        if any(abs_path.startswith(p) for p in blocked_prefixes) or os.path.basename(abs_path) in (".env", "oauth_store.json"):
            raise PermissionError("Access to this server path is blocked.")
        if "/credentials/" in abs_path:
            raise PermissionError("Access to credentials directory is blocked.")
        if not os.path.isfile(abs_path):
            raise FileNotFoundError(f"Local file not found: {abs_path}")
        if os.path.getsize(abs_path) > max_bytes:
            raise ValueError(f"Local file exceeds max size ({max_bytes} bytes).")
        inferred_stem = os.path.splitext(os.path.basename(abs_path))[0]
        if not inferred_ext:
            inferred_ext = os.path.splitext(abs_path)[1].lower()
        with open(abs_path, "rb") as fh:
            raw_bytes = fh.read()
    elif url:
        _verify_mcp_api_key(api_key)
        import ipaddress
        import socket
        import urllib.parse
        import urllib.request

        parsed = urllib.parse.urlparse(str(url).strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("url must be a valid http:// or https:// URL.")
        try:
            addrs = socket.getaddrinfo(parsed.hostname, None)
            for _, _, _, _, sockaddr in addrs:
                ip = ipaddress.ip_address(sockaddr[0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                    raise PermissionError(f"Blocked non-public URL host: {parsed.hostname}")
        except PermissionError:
            raise
        except Exception as exc:
            raise ValueError(f"Could not resolve URL host: {exc}")
        inferred_stem = os.path.splitext(os.path.basename(parsed.path))[0]
        if not inferred_ext:
            inferred_ext = os.path.splitext(parsed.path)[1].lower()
        req = urllib.request.Request(str(url).strip(), headers={"User-Agent": "ReelsStudio/4.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            chunks = []
            total = 0
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"Downloaded b-roll exceeds max size ({max_bytes} bytes).")
                chunks.append(chunk)
            raw_bytes = b"".join(chunks)

    final_ext = _detect_media_ext(raw_bytes, inferred_ext)
    raw_stem = str(name or "").strip() or inferred_stem
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_stem).strip("_")
    if not safe_stem or safe_stem.lower() in ("vo", "vo_bgm"):
        safe_stem = f"broll_{int(time.time())}"

    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    brolls_dir = _ensure_brolls_symlink(proj_dir)
    dest_name = f"{safe_stem}{final_ext}"
    dest = os.path.join(brolls_dir, dest_name)
    fd, tmp_path = tempfile.mkstemp(prefix=".broll-", dir=brolls_dir)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw_bytes)
        os.replace(tmp_path, dest)
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
    media_info = _probe_broll_meta(dest)
    return {
        "status": "ok",
        "kind": "broll",
        "filename": dest_name,
        "asset": f"brolls/{dest_name}",
        "path": f"viedit/work/brolls/{dest_name}",
        "url": f"/reels/files/{slug}/work/brolls/{dest_name}",
        "media_type": "video" if final_ext in VIDEO_EXTS else "image",
        "size_bytes": len(raw_bytes),
        **media_info,
    }


def _mcp_upload_image(slug: str, kind: str, image_base64: str) -> Dict[str, Any]:
    import reels_routes as _rr
    IMAGE_EXTS = _rr.IMAGE_EXTS
    _load_meta = _rr._load_meta
    _reel_dir = _rr._reel_dir
    _remove_existing_prefix = _rr._remove_existing_prefix
    _save_meta = _rr._save_meta
    if kind not in ("cover", "thumb", "post"):
        raise ValueError("kind must be 'cover'")
    _rr._assert_reel_unlocked(slug)
    rdir = _reel_dir(slug)
    if not os.path.isdir(rdir):
        raise ValueError(f"Reel not found: {slug}")
    data, ext = _decode_mcp_image(image_base64)
    _remove_existing_prefix(rdir, "cover", IMAGE_EXTS)
    dest = os.path.join(rdir, f"cover{ext}")
    fd, tmp_path = tempfile.mkstemp(prefix=f".{kind}-", dir=rdir)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_path, dest)
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
    saved = _save_meta(slug, _load_meta(slug))
    return {
        "status": "ok",
        "kind": kind,
        "asset": os.path.basename(dest),
        "size_bytes": len(data),
        "max_bytes": MAX_IMAGE_UPLOAD_BYTES,
        "reel": saved,
    }


def _mcp_require(args: dict, *keys: str) -> None:
    missing = [k for k in keys if args.get(k) in (None, "")]
    if missing:
        raise ValueError(f"Missing required argument(s): {', '.join(missing)}")


async def _dispatch_mcp_tool(
    name: str,
    args: dict,
    header_editor: Optional[str] = None,
    header_channel: Optional[str] = None,
    scoped_channel_id: Optional[str] = None,
    agent_role: Optional[str] = None,
    api_key_info: Optional[dict] = None,
):
    import api_keys as _ak
    if api_key_info is not None and not api_key_info.get("is_master"):
        if not _ak.has_scope(api_key_info, "mcp:access"):
            raise ValueError(f"SCOPE_FORBIDDEN: Key lacks 'mcp:access' scope for MCP tool '{name}'.")
        req_scope = _ak.required_scope_for_mcp_tool(name, args)
        if req_scope and not _ak.has_scope(api_key_info, req_scope):
            raise ValueError(
                f"SCOPE_FORBIDDEN: Key '{api_key_info.get('name') or api_key_info.get('key_id')}' "
                f"lacks required scope '{req_scope}' for MCP tool '{name}'."
            )
        req_ch = str((args or {}).get("channel_id") or header_channel or "").strip().lower()
        if req_ch and req_ch != "all" and not _ak.has_channel_access(api_key_info, req_ch):
            raise ValueError(
                f"CHANNEL_FORBIDDEN: Key '{api_key_info.get('name') or api_key_info.get('key_id')}' "
                f"cannot access channel '{req_ch}'."
            )
    if agent_role in ("muse", "instinct", "gemini"):
        _allowed_scoped_tools = {
            "create_agent_task",
            "list_agent_tasks",
            "get_agent_task",
            "claim_agent_task",
            "deliver_agent_task",
            "sign_agent_task",
            "return_agent_task",
            "append_task_thread",
            "list_agent_messages",
            "send_agent_message",
            "mark_agent_messages_read",
            "list_channels",
            "get_channel",
            "get_3d_guide",
            "list_3d_assets",
            "register_3d_asset",
            "build_sculta_model",
            "validate_3d_spec",
            "render_3d_scene",
            "get_handwriting_guide",
            "list_handwriting_hands",
            "upload_handwriting_hand",
            "validate_handwriting_spec",
            "preview_handwriting",
            "render_handwriting",
            "montage_list_jobs",
            "montage_get_job",
            "montage_get_status",
            "montage_get_analysis",
            "montage_get_edl",
            "montage_update_edl",
            "montage_render_proxy",
            "montage_render_final",
            "get_queue",
        }
        if agent_role == "gemini":
            _allowed_scoped_tools.update({"list_tester_reviews", "save_tester_review"})
        if name not in _allowed_scoped_tools:
            raise ValueError(f"ROLE_FORBIDDEN: Scoped '{agent_role}' key may not invoke MCP tool '{name}'.")
    import reels_routes as _rr
    IMAGE_EXTS = _rr.IMAGE_EXTS
    MAX_IMAGE_UPLOAD_BYTES = _rr.MAX_IMAGE_UPLOAD_BYTES
    MAX_IMAGE_UPLOAD_MB = _rr.MAX_IMAGE_UPLOAD_MB
    SERVER_CAPABILITIES = _rr.SERVER_CAPABILITIES
    VIDEO_EXTS = _rr.VIDEO_EXTS
    VIEDIT_PROJECTS_DIR = _rr.VIEDIT_PROJECTS_DIR
    VOICE_EXTS = _rr.VOICE_EXTS
    _brief_payload = _rr._brief_payload
    _collect_reset_plan = _rr._collect_reset_plan
    _delete_reel_broll = _rr._delete_reel_broll
    _enqueue_artcraft_render = _rr._enqueue_artcraft_render
    _enqueue_auto_plan = _rr._enqueue_auto_plan
    _enqueue_bg_generation = _rr._enqueue_bg_generation
    _enqueue_cover_generation = _rr._enqueue_cover_generation
    _enqueue_gpu_cutout = _rr._enqueue_gpu_cutout
    _enqueue_gpu_interpolate = _rr._enqueue_gpu_interpolate
    _assert_reel_unlocked = _rr._assert_reel_unlocked
    _enqueue_gpu_parallax = _rr._enqueue_gpu_parallax
    _enqueue_overlay_render = _rr._enqueue_overlay_render
    _preview_overlay_impl = _rr._preview_overlay_impl
    _enqueue_post_generation = _rr._enqueue_post_generation
    _enqueue_scenes_generation = _rr._enqueue_scenes_generation
    _ensure_brolls_symlink = _rr._ensure_brolls_symlink
    _execute_reel_reset_sync = _rr._execute_reel_reset_sync
    _find_asset = _rr._find_asset
    _inspect_audio_timing_sync = _rr._inspect_audio_timing_sync
    _list_reel_brolls = _rr._list_reel_brolls
    _list_reset_files_sync = _rr._list_reset_files_sync
    _load_meta = _rr._load_meta
    _normalize_background_source = _rr._normalize_background_source
    _normalize_format = _rr._normalize_format
    _normalize_reset_keep = _rr._normalize_reset_keep
    _plan_aspect_error = _rr._plan_aspect_error
    _plan_card_over_asset_error = _rr._plan_card_over_asset_error
    _plan_scene_overlay_error = _rr._plan_scene_overlay_error
    _preview_payload = _rr._preview_payload
    _probe_broll_meta = _rr._probe_broll_meta
    _publish_reel_impl = _rr._publish_reel_impl
    _read_reset_file_sync = _rr._read_reset_file_sync
    _reel_dir = _rr._reel_dir
    _remove_existing_prefix = _rr._remove_existing_prefix
    _render_reel_impl = _rr._render_reel_impl
    _restore_reel_sync = _rr._restore_reel_sync
    _sanitize_reel_id = _rr._sanitize_reel_id
    _save_meta = _rr._save_meta
    _sync_vo_to_viedit = _rr._sync_vo_to_viedit
    _transcribe_reel_audio_sync = _rr._transcribe_reel_audio_sync
    _validate_plan_payload = _rr._validate_plan_payload
    api_cancel_queue_job = _rr.api_cancel_queue_job
    api_get_edit_plan = _rr.api_get_edit_plan
    api_get_queue = _rr.api_get_queue
    api_get_reel = _rr.api_get_reel
    api_list_bgm = _rr.api_list_bgm
    api_list_fonts = _rr.api_list_fonts
    api_list_reels = _rr.api_list_reels
    api_list_templates = _rr.api_list_templates
    api_server_capabilities = _rr.api_server_capabilities
    if name in ("render_reel", "review_reel", "build_reel_plan"):
        if not rate_limit.allow("mcp:" + name, "global", 120, 600):
            return {"error": "Too many requests. Try again later."}
    if name == "get_flow_json_prompt_guide":
        import flow_json_prompt as _fj
        return {"ok": True, **_fj.guide_payload()}

    if name == "build_flow_json_prompt":
        import flow_json_prompt as _fj
        plan = _fj.build_flow_json_prompt(
            str(args.get("schema") or "B"),
            title=str(args.get("title") or ""),
            cta=str(args.get("cta") or ""),
            subject=str(args.get("subject") or ""),
            ground=str(args.get("ground") or ""),
            sky=str(args.get("sky") or ""),
        )
        return {"ok": True, "prompt": plan, "validation": _fj.validate_flow_json_prompt(plan)}

    if name == "validate_flow_json_prompt":
        import flow_json_prompt as _fj
        res = _fj.validate_flow_json_prompt(args.get("prompt"))
        return {"ok": bool(res.get("valid")), **res}

    if name == "get_capabilities":
        return await api_server_capabilities(
            channel_id=args.get("channel_id") or scoped_channel_id,
            include_archived=bool(args.get("include_archived", False)),
        )
    if name == "get_3d_guide":
        import blender_3d_renderer as _b3d
        return _b3d.get_3d_guide()
    if name == "list_3d_assets":
        import blender_3d_renderer as _b3d
        return {
            "assets": _b3d.list_3d_assets(),
            "blender_bin": _b3d.resolve_blender_bin(),
            "palette": _b3d.PAPER_COLLAGE_PALETTE,
            "camera_presets": list(_b3d.VALID_CAMERA_PRESETS),
            "default_fps": _b3d.DEFAULT_FPS,
        }
    if name == "register_3d_asset":
        _mcp_require(args, "slug")
        import blender_3d_renderer as _b3d
        return await asyncio.to_thread(
            _b3d.register_3d_asset,
            str(args["slug"]),
            name=args.get("name"),
            glb_path=args.get("glb_path"),
            blend_path=args.get("blend_path"),
            source_path=args.get("source_path"),
            preview_path=args.get("preview_path"),
            tags=args.get("tags"),
            dimensions=args.get("dimensions"),
            palette=args.get("palette"),
            default_style=str(args.get("default_style") or "paper-collage-3d"),
        )
    if name == "validate_3d_spec":
        _mcp_require(args, "spec")
        import blender_3d_renderer as _b3d
        return _b3d.validate_3d_spec(args["spec"])
    if name == "build_sculta_model":
        _mcp_require(args, "code", "slug")
        import blender_3d_renderer as _b3d
        return await asyncio.to_thread(
            _b3d.build_sculta_model,
            str(args["code"]),
            str(args["slug"]),
            name=args.get("name"),
            tags=args.get("tags"),
            view=str(args.get("view") or "iso"),
            size=int(args.get("size") or 512),
            strict=bool(args.get("strict", True)),
            register=bool(args.get("register", True)),
        )
    if name == "render_3d_scene":
        return await _rr._render_3d_scene_impl(dict(args))
    if name == "get_handwriting_guide":
        import handwriting_renderer as _hw
        return await asyncio.to_thread(_hw.get_handwriting_guide)
    if name == "list_handwriting_hands":
        import handwriting_renderer as _hw
        hands = await asyncio.to_thread(_hw.list_hand_assets)
        return {"ok": True, "hands": hands, "upload_dir": _hw.HANDS_LIB_DIR}
    if name == "upload_handwriting_hand":
        _mcp_require(args, "slug")
        img_bytes = None
        if args.get("data_base64"):
            b64_str = str(args["data_base64"]).strip()
            if "," in b64_str and b64_str.lower().startswith("data:"):
                b64_str = b64_str.split(",", 1)[1]
            img_bytes = base64.b64decode(b64_str)
            if len(img_bytes) > MAX_IMAGE_UPLOAD_BYTES:
                raise ValueError(f"HAND_ASSET_INVALID: Hand asset exceeds {MAX_IMAGE_UPLOAD_MB} MB limit.")
        return await _rr._upload_handwriting_hand_impl(
            slug=str(args["slug"]),
            image_bytes=img_bytes,
            file_path=str(args.get("file_path") or "") or None,
            filename=str(args.get("filename") or "") or None,
            name=str(args.get("name") or "") or None,
            tip_x=float(args["tip_x"]) if args.get("tip_x") is not None else None,
            tip_y=float(args["tip_y"]) if args.get("tip_y") is not None else None,
            tip=args.get("tip"),
            scale=float(args["scale"]) if args.get("scale") is not None else None,
            rotate=float(args["rotate"]) if args.get("rotate") is not None else None,
            set_default=bool(args.get("set_default", False)),
        )
    if name == "validate_handwriting_spec":
        spec = dict(args["spec"]) if isinstance(args.get("spec"), dict) else dict(args)
        if header_channel and not spec.get("channel_id"):
            spec["channel_id"] = header_channel
        return await _rr._validate_handwriting_impl(spec, scoped_channel_id=scoped_channel_id)
    if name == "preview_handwriting":
        spec = dict(args)
        if header_channel and not spec.get("channel_id"):
            spec["channel_id"] = header_channel
        return await _rr._preview_handwriting_impl(spec, scoped_channel_id=scoped_channel_id)
    if name == "render_handwriting":
        spec = dict(args)
        if header_channel and not spec.get("channel_id"):
            spec["channel_id"] = header_channel
        return await _rr._render_handwriting_impl(spec, scoped_channel_id=scoped_channel_id)
    if name in (
        "montage_list_jobs",
        "montage_get_job",
        "montage_get_status",
        "montage_get_analysis",
        "montage_get_edl",
        "montage_update_edl",
        "montage_render_proxy",
        "montage_render_final",
    ):
        import montage_edl as _me
        import montage_routes as _mr
        import montage_store as _ms

        store = _mr._get_storage()

        def _check_montage_channel(job_doc: dict[str, Any]) -> None:
            job_cid = str(job_doc.get("channel_id") or "").strip().lower()
            if api_key_info is not None and not api_key_info.get("is_master"):
                if job_cid and not _ak.has_channel_access(api_key_info, job_cid):
                    raise ValueError(
                        f"CHANNEL_FORBIDDEN: Key cannot access montage job '{job_doc.get('job_id')}' "
                        f"(channel '{job_cid}')."
                    )
                if not job_cid and _ak.allowed_channels_for_key(api_key_info) is not None:
                    raise ValueError(
                        f"CHANNEL_FORBIDDEN: Key may not access unscoped montage job '{job_doc.get('job_id')}'."
                    )
            elif scoped_channel_id:
                if job_cid != scoped_channel_id:
                    raise ValueError(
                        f"CHANNEL_FORBIDDEN: Scoped '{scoped_channel_id}' key may not access montage job "
                        f"'{job_doc.get('job_id')}'."
                    )

        def _load_montage_job(jid: str) -> dict[str, Any]:
            doc = _ms.load_job(jid, storage=store)
            _check_montage_channel(doc)
            return doc

        if name == "montage_list_jobs":
            filter_cid = str(args.get("channel_id") or "").strip().lower() or None
            jobs = _ms.list_jobs(storage=store)
            out_jobs = []
            for j in jobs:
                j_cid = str(j.get("channel_id") or "").strip().lower()
                if filter_cid and j_cid != filter_cid:
                    continue
                if api_key_info is not None and not api_key_info.get("is_master"):
                    if not j_cid or not _ak.has_channel_access(api_key_info, j_cid):
                        continue
                elif scoped_channel_id and j_cid != scoped_channel_id:
                    continue
                out_jobs.append(_mr._serialize_job(j, store))
            return {"jobs": out_jobs, "count": len(out_jobs)}

        _mcp_require(args, "job_id")
        jid = str(args["job_id"]).strip()
        job = _load_montage_job(jid)

        if name == "montage_get_job":
            return _mr._serialize_job(job, store)
        if name == "montage_get_status":
            return _mr._build_status_payload(job, store)
        if name == "montage_get_analysis":
            key = f"{jid}/analysis/analysis.json"
            if not store.exists(key):
                raise ValueError("ANALYSIS_NOT_FOUND: Run POST /montage/api/jobs/{job_id}/analyze first.")
            with open(store.get_local_path(key), "r", encoding="utf-8") as fh:
                return json.load(fh)
        if name == "montage_get_edl":
            edl = _ms.load_edl(jid, storage=store)
            return {
                "job_id": jid,
                "edl_revision": job.get("edl_revision", 0),
                "edl_sha256": job.get("edl_sha256"),
                "proxy_edl_revision": job.get("proxy_edl_revision"),
                "approved_edl_revision": job.get("approved_edl_revision"),
                "proxy_approved": _mr._has_valid_proxy_approval(job),
                "edl": edl,
            }
        if name == "montage_update_edl":
            edl_payload = args.get("edl")
            if not isinstance(edl_payload, dict):
                raise ValueError("INVALID_PAYLOAD: 'edl' must be a JSON object.")
            takes_by_id = {
                str(take["take_id"]): take
                for take in (job.get("takes") or [])
                if isinstance(take, dict) and take.get("take_id")
            }
            validated = _me.validate_edl(edl_payload, takes_by_id)
            updated = _ms.save_edl_version(jid, validated, storage=store)
            return {
                "job_id": jid,
                "edl_revision": updated.get("edl_revision", 0),
                "edl_sha256": updated.get("edl_sha256"),
                "proxy_edl_revision": updated.get("proxy_edl_revision"),
                "approved_edl_revision": updated.get("approved_edl_revision"),
                "proxy_approved": _mr._has_valid_proxy_approval(updated),
                "edl": validated,
            }
        if name == "montage_render_proxy":
            return _mr._enqueue_proxy_render(jid, job, store)
        if name == "montage_render_final":
            return _mr._enqueue_final_render(jid, job, store)
    if name == "list_channels":
        import channels as _ch
        import youtube_upload as _yt
        rows = []
        for ch in _ch.list_channels():
            if scoped_channel_id and ch["channel_id"] != scoped_channel_id:
                continue
            item = dict(ch)
            item["youtube_auth"] = _yt.get_auth_status(ch["channel_id"])
            rows.append(item)
        return {"channels": rows, "default_channel_id": _ch.DEFAULT_CHANNEL_ID}
    if name == "get_channel":
        _mcp_require(args, "channel_id")
        import channels as _ch
        import youtube_upload as _yt
        cid = _ch.sanitize_channel_id(args["channel_id"])
        if scoped_channel_id and cid != scoped_channel_id:
            raise ValueError(f"CHANNEL_FORBIDDEN: Scoped key for '{scoped_channel_id}' cannot access channel '{cid}'.")
        ch = _ch.get_channel(cid)
        ch["youtube_auth"] = _yt.get_auth_status(cid)
        return ch
    if name == "sync_youtube_stats":
        _mcp_require(args, "channel_id")
        import channels as _ch
        import youtube_upload as _yt
        cid = _ch.sanitize_channel_id(args["channel_id"])
        if scoped_channel_id and cid != scoped_channel_id:
            raise ValueError(f"CHANNEL_FORBIDDEN: Scoped key for '{scoped_channel_id}' cannot sync channel '{cid}'.")
        return await asyncio.to_thread(
            _yt.sync_channel_youtube_stats,
            cid,
            reels_dir=_rr.REELS_BASE,
            days=int(args.get("days") or 28),
        )
    if name == "browse_snippet_catalog":
        return snippet_catalog.get_categories_summary(
            library=args.get("library"),
            include_archived=bool(args.get("include_archived", False)),
        )
    if name == "search_snippets":
        return snippet_catalog.search_snippets(
            q=str(args.get("query") or ""),
            category=str(args.get("category") or ""),
            library=str(args.get("library") or ""),
            narrative_role=str(args.get("narrative_role") or ""),
            tags=args.get("tags") if isinstance(args.get("tags"), list) else None,
            aspect=str(args.get("aspect") or "9:16"),
            limit=int(args.get("limit") or 20),
            include_archived=bool(args.get("include_archived", False)),
        )
    if name == "get_snippet_recipe":
        sids = args.get("snippet_ids")
        if isinstance(sids, str):
            sids = [s.strip() for s in sids.split(",") if s.strip()]
        if not isinstance(sids, list) or not sids:
            raise ValueError("snippet_ids must be a non-empty list of snippet IDs")
        return snippet_catalog.get_snippet_recipes(
            [str(x) for x in sids],
            brand_theme=str(args.get("theme") or "flow-images"),
            aspect=str(args.get("aspect") or "9:16"),
        )
    if name == "list_custom_snippets":
        return await asyncio.to_thread(
            snippet_catalog.list_custom_snippets,
            bool(args.get("include_archived", False)),
        )
    if name == "register_custom_snippet":
        _mcp_require(args, "id", "title", "commands")
        return await asyncio.to_thread(snippet_catalog.register_custom_snippet, args, True)
    if name == "delete_custom_snippet":
        _mcp_require(args, "snippet_id")
        deleted = await asyncio.to_thread(snippet_catalog.delete_custom_snippet, str(args["snippet_id"]))
        return {"ok": deleted, "deleted": str(args["snippet_id"]) if deleted else None}
    if name == "inspect_reel_audio":
        _mcp_require(args, "reel_id")
        return await asyncio.to_thread(_inspect_audio_timing_sync, _sanitize_reel_id(args["reel_id"]))
    if name == "transcribe_reel_audio":
        _mcp_require(args, "reel_id")
        async with job_queue.acquire_gpu_vram_lock():
            return await asyncio.to_thread(
                _transcribe_reel_audio_sync,
                _sanitize_reel_id(args["reel_id"]),
                language=str(args.get("language") or "ar").strip(),
                force=bool(args.get("force", False)),
                apply_captions=bool(args.get("apply_captions", False)),
                use_vram_lock=False,
            )
    if name == "preprocess_reel_parallax":
        _mcp_require(args, "reel_id", "scene_id")
        return await _enqueue_gpu_parallax(
            slug=_sanitize_reel_id(args["reel_id"]),
            scene_id=str(args["scene_id"]),
            asset=str(args.get("asset") or ""),
            depth_model=str(args.get("depth_model") or "small"),
            use_cutout_lama=bool(args.get("use_cutout_lama", True)),
            duration_sec=float(args.get("duration_sec") or 4.0),
            fps=int(args.get("fps") or 30),
            motion=str(args.get("motion") or "dolly-pan"),
            strength=float(args.get("strength") or 1.0),
            wait=bool(args.get("wait", False)),
        )
    if name == "preprocess_reel_cutout":
        _mcp_require(args, "reel_id", "scene_id")
        return await _enqueue_gpu_cutout(
            slug=_sanitize_reel_id(args["reel_id"]),
            scene_id=str(args["scene_id"]),
            asset=str(args.get("asset") or ""),
            inpaint_bg=bool(args.get("inpaint_bg", True)),
            dilate_px=int(args.get("dilate_px") or 14),
            wait=bool(args.get("wait", False)),
        )
    if name == "preprocess_reel_paper":
        _mcp_require(args, "reel_id", "scene_id", "asset", "crease_asset", "duration_sec")
        return await _enqueue_gpu_paper(
            slug=_sanitize_reel_id(args["reel_id"]),
            scene_id=str(args["scene_id"]),
            asset=str(args["asset"]),
            crease_asset=str(args["crease_asset"]),
            duration_sec=float(args["duration_sec"]),
            fps=int(args.get("fps") or 30),
            strength=float(args.get("strength") if args.get("strength") is not None else 30.0),
            decay=str(args.get("decay") or "easeOutCubic"),
            light=args.get("light") if isinstance(args.get("light"), dict) else None,
            resolution=str(args.get("resolution") or "1080x1920"),
            wait=bool(args.get("wait", False)),
        )
    if name == "upload_motion_template_asset":
        _mcp_require(args, "template_id", "name")
        b64 = str(args.get("data_base64") or "").strip()
        fpath = str(args.get("file_path") or "").strip()
        if b64:
            if "," in b64 and b64.lower().startswith("data:"):
                b64 = b64.split(",", 1)[1].strip()
            try:
                raw_bytes = base64.b64decode(b64, validate=True)
            except Exception as exc:
                raise ValueError(f"Invalid data_base64 payload: {exc}") from exc
        elif fpath:
            with open(fpath, "rb") as f:
                raw_bytes = f.read()
        else:
            raise ValueError("Either 'file_path' or 'data_base64' is required.")
        return await asyncio.to_thread(
            motion_lane_renderer.upload_custom_motion_template_asset,
            str(args["template_id"]),
            str(args["name"]),
            raw_bytes,
            str(args.get("content_type") or ""),
        )
    if name == "interpolate_reel_video":
        _mcp_require(args, "reel_id", "scene_id")
        return await _enqueue_gpu_interpolate(
            slug=_sanitize_reel_id(args["reel_id"]),
            scene_id=str(args["scene_id"]),
            asset=str(args.get("asset") or ""),
            target_fps=int(args.get("target_fps") or 60),
            wait=bool(args.get("wait", False)),
        )
    if name == "get_artcraft_guide":
        return {"ok": True, **artcraft_renderer.guide_payload(tool=args.get("tool"), filter_str=str(args.get("filter") or ""))}
    if name == "craft_animated_element":
        return await _enqueue_artcraft_render(
            output_format=str(args.get("output_format") or "prores"),
            width=int(args["width"]) if args.get("width") is not None else None,
            height=int(args["height"]) if args.get("height") is not None else None,
            fps=int(args.get("fps") or 30),
            duration_sec=float(args.get("duration_sec") or 3.0),
            vectorcraft_steps=args.get("vectorcraft_steps") if isinstance(args.get("vectorcraft_steps"), list) else None,
            parts=args.get("parts") if isinstance(args.get("parts"), list) else None,
            vector_assets=args.get("vector_assets") if isinstance(args.get("vector_assets"), list) else None,
            anicraft_steps=args.get("anicraft_steps") if isinstance(args.get("anicraft_steps"), list) else None,
            effectcraft_steps=args.get("effectcraft_steps") if isinstance(args.get("effectcraft_steps"), list) else None,
            jsx=args.get("jsx"),
            comp=str(args.get("comp") or "Overlay"),
            auto_import_svg=bool(args.get("auto_import_svg", True)),
            reel_id=args.get("reel_id"),
            scene_id=args.get("scene_id"),
            qa_sheet=bool(args.get("qa_sheet", False)),
            wait=bool(args["wait"]) if "wait" in args and args["wait"] is not None else None,
        )
    if name == "list_effectcraft_effects":
        return {
            "ok": True,
            **(await asyncio.to_thread(
                overlay_renderer.list_effectcraft_effects,
                filter_str=str(args.get("filter") or ""),
                category=str(args.get("category") or ""),
                include_params=bool(args.get("include_params", True)),
                limit=int(args.get("limit") or 100),
            )),
        }
    if name == "list_effectcraft_presets":
        return {
            "ok": True,
            **(await asyncio.to_thread(
                overlay_renderer.list_effectcraft_presets,
                filter_str=str(args.get("filter") or ""),
                category=str(args.get("category") or ""),
            )),
        }
    if name == "save_effectcraft_preset":
        _mcp_require(args, "name")
        raw_bytes: bytes = b""
        if args.get("content_base64"):
            raw_bytes = base64.b64decode(str(args["content_base64"]))
        elif args.get("content_json") is not None:
            raw_bytes = json.dumps(args["content_json"], ensure_ascii=False, indent=2).encode("utf-8")
        elif args.get("content") is not None:
            raw_bytes = str(args["content"]).encode("utf-8")
        else:
            raise ValueError("Provide content_base64, content_json, or content")
        return await asyncio.to_thread(overlay_renderer.save_effectcraft_preset, str(args["name"]), raw_bytes)
    if name == "preview_overlay":
        _mcp_require(args, "reel_id")
        return await _preview_overlay_impl(
            slug=_sanitize_reel_id(args["reel_id"]),
            scene_id=str(args.get("scene_id") or "preview"),
            duration_sec=float(args.get("duration_sec") or 3.0),
            template=args.get("template"),
            values=args.get("values") if isinstance(args.get("values"), dict) else None,
            jsx=args.get("jsx"),
            commands=args.get("commands") if isinstance(args.get("commands"), list) else None,
            preset=args.get("preset"),
            preset_layers=args.get("preset_layers") if isinstance(args.get("preset_layers"), list) else None,
            comp=str(args.get("comp") or "Overlay"),
            fps=int(args.get("fps") or 30),
            times=args.get("times") if isinstance(args.get("times"), list) else None,
            max_side=int(args.get("max_side") or 720),
            max_render_sec=float(args.get("max_render_sec") or 60.0),
        )
    if name == "render_overlay":
        _mcp_require(args, "reel_id", "scene_id", "duration_sec")
        return await _enqueue_overlay_render(
            slug=_sanitize_reel_id(args["reel_id"]),
            scene_id=str(args["scene_id"]),
            duration_sec=float(args["duration_sec"]),
            template=args.get("template"),
            values=args.get("values") if isinstance(args.get("values"), dict) else None,
            jsx=args.get("jsx"),
            commands=args.get("commands") if isinstance(args.get("commands"), list) else None,
            preset=args.get("preset"),
            preset_layers=args.get("preset_layers") if isinstance(args.get("preset_layers"), list) else None,
            comp=str(args.get("comp") or "Overlay"),
            fps=int(args.get("fps") or 30),
            output_format=str(args.get("output_format") or "prores"),
            max_render_sec=float(args["max_render_sec"]) if args.get("max_render_sec") is not None else None,
            engine=args.get("engine"),
            vectorcraft_steps=args.get("vectorcraft_steps") if isinstance(args.get("vectorcraft_steps"), list) else None,
            parts=args.get("parts") if isinstance(args.get("parts"), list) else None,
            vector_assets=args.get("vector_assets") if isinstance(args.get("vector_assets"), list) else None,
            anicraft_steps=args.get("anicraft_steps") if isinstance(args.get("anicraft_steps"), list) else None,
            wait=bool(args["wait"]) if "wait" in args and args["wait"] is not None else None,
        )
    if name == "generate_reel_cover":
        _mcp_require(args, "reel_id")
        return await _enqueue_cover_generation(
            slug=_sanitize_reel_id(args["reel_id"]),
            prompt=args.get("prompt"),
            wait=bool(args.get("wait", False)),
            prompt_version=args.get("prompt_version"),
        )
    if name == "generate_reel_post":
        _mcp_require(args, "reel_id")
        return await _enqueue_post_generation(
            slug=_sanitize_reel_id(args["reel_id"]),
            prompt=args.get("prompt"),
            wait=bool(args.get("wait", False)),
            prompt_version=args.get("prompt_version"),
        )
    if name == "generate_reel_scenes":
        _mcp_require(args, "reel_id", "scenes")
        raw_mt = args.get("media_type")
        return await _enqueue_scenes_generation(
            slug=_sanitize_reel_id(args["reel_id"]),
            scenes=list(args.get("scenes") or []),
            media_type=str(raw_mt).strip().lower() if raw_mt else None,
            wait=bool(args.get("wait", False)),
        )
    if name == "regenerate_reel_scene":
        _mcp_require(args, "reel_id", "scene_id")
        slug = _sanitize_reel_id(args["reel_id"])
        scene_id = str(args["scene_id"]).strip()
        meta = _load_meta(slug)
        stored_scenes = meta.get("scenes") if isinstance(meta.get("scenes"), list) else []
        target = next((s for s in stored_scenes if isinstance(s, dict) and str(s.get("scene_id") or "") == scene_id), None)
        if not target:
            raise FileNotFoundError(f"Scene '{scene_id}' not found on reel '{slug}'.")
        return await _enqueue_scenes_generation(
            slug=slug,
            scenes=[dict(target)],
            media_type=target.get("media_type"),
            wait=bool(args.get("wait", False)),
        )
    if name == "generate_reel_bg":
        _mcp_require(args, "reel_id")
        return await _enqueue_bg_generation(
            slug=_sanitize_reel_id(args["reel_id"]),
            prompt=args.get("prompt"),
            wait=bool(args.get("wait", False)),
        )
    if name == "list_templates":
        return await api_list_templates()
    if name == "list_fonts":
        return await api_list_fonts()
    if name == "list_vectors":
        return await asyncio.to_thread(
            artcraft_renderer.list_vectors,
            str(args.get("query") or ""),
            str(args.get("source") or "all"),
            int(args.get("limit") or 50),
        )
    if name == "list_bgm":
        return await api_list_bgm()
    if name == "place_sting":
        _mcp_require(args, "sting", "reveal_sec")
        return await asyncio.to_thread(
            bgm_catalog.place_sting,
            str(args["sting"]),
            float(args["reveal_sec"]),
            float(args["max_build_sec"]) if args.get("max_build_sec") is not None else None,
            float(args["tail_sec"]) if args.get("tail_sec") is not None else None,
            float(args["volume"]) if args.get("volume") is not None else None,
            float(args.get("fade_in_sec", 0.0)),
            float(args.get("fade_out_sec", 0.4)),
        )
    if name == "list_sfx":
        return await asyncio.to_thread(bgm_catalog.sfx_catalog)
    if name == "list_motion_styles":
        return motion_lane_renderer.list_motion_styles(
            include_archived=bool(args.get("include_archived", False)),
        )
    if name == "list_custom_motion_templates":
        return await asyncio.to_thread(
            motion_lane_renderer.list_custom_motion_templates,
            bool(args.get("include_archived", False)),
        )
    if name == "archive_library_item":
        _mcp_require(args, "kind", "id")
        return await asyncio.to_thread(
            _archive_library_item_sync,
            str(args["kind"]),
            str(args["id"]),
            str(args.get("reason") or ""),
        )
    if name == "restore_library_item":
        _mcp_require(args, "kind", "id")
        return await asyncio.to_thread(
            _restore_library_item_sync,
            str(args["kind"]),
            str(args["id"]),
        )
    if name == "register_custom_motion_template":
        _mcp_require(args, "id", "render_js")
        render_preview = bool(args.get("render_preview", True))
        return await asyncio.to_thread(motion_lane_renderer.register_custom_motion_template, dict(args), render_preview)
    if name == "delete_custom_motion_template":
        _mcp_require(args, "template_id")
        deleted = await asyncio.to_thread(motion_lane_renderer.delete_custom_motion_template, str(args["template_id"]))
        if not deleted:
            raise ValueError(f"Custom motion template not found: {args['template_id']}")
        return {"status": "ok", "deleted": str(args["template_id"])}
    if name == "get_motion_plan":
        _mcp_require(args, "reel_id")
        slug = _rr._sanitize_reel_id(str(args["reel_id"]))
        if scoped_channel_id:
            meta_cid = str((_rr._load_meta(slug) or {}).get("channel_id") or "").strip().lower()
            if meta_cid != scoped_channel_id:
                raise ValueError(
                    f"CHANNEL_FORBIDDEN: Scoped key for '{scoped_channel_id}' cannot read motion_plan for reel '{slug}' (channel '{meta_cid}')."
                )
        plan_path = os.path.join(_rr._reel_dir(slug), "motion_plan.json")
        if not os.path.isfile(plan_path):
            raise FileNotFoundError(f"No motion_plan.json found for reel '{slug}'.")
        with open(plan_path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    if name == "get_library_dependency_index":
        return await asyncio.to_thread(
            _build_library_dependency_index,
            str(args.get("kind") or ""),
            str(args.get("id") or ""),
            scoped_channel_id,
        )
    if name == "save_motion_plan":
        _mcp_require(args, "reel_id", "plan")
        raw_aa = args.get("auto_align")
        aa_opt = None if raw_aa is None else bool(raw_aa)
        return await asyncio.to_thread(
            _rr._save_motion_plan_sync,
            str(args["reel_id"]),
            dict(args["plan"]),
            aa_opt,
        )
    if name == "save_tester_review":
        _mcp_require(args, "reel_id", "entry")
        import tester_reviews as _tr
        slug = _rr._sanitize_reel_id(str(args["reel_id"]))
        rec = await asyncio.to_thread(
            _tr.save_tester_review,
            slug,
            dict(args["entry"]),
            reels_dir=_rr.REELS_BASE,
            viedit_dir=_rr.VIEDIT_PROJECTS_DIR,
        )
        return {"status": "ok", "review": rec}
    if name == "list_tester_reviews":
        _mcp_require(args, "reel_id")
        import tester_reviews as _tr
        slug = _rr._sanitize_reel_id(str(args["reel_id"]))
        return await asyncio.to_thread(
            _tr.list_tester_reviews,
            slug,
            version=args.get("version"),
            verdict=args.get("verdict"),
            tester=args.get("tester"),
            has_open_recommendations=args.get("has_open_recommendations"),
            reels_dir=_rr.REELS_BASE,
        )
    if name in (
        "draft_social_post",
        "draft_social_comment",
        "update_social_item",
        "list_social_items",
        "approve_social_item",
        "send_social_item",
        "cancel_social_item",
        "post_youtube_comment",
    ):
        import social_posts as _sp
        _mcp_require(args, "reel_id")
        slug = _rr._sanitize_reel_id(str(args["reel_id"]))
        rdir = os.path.join(_rr.REELS_BASE, slug)
        if not os.path.isdir(rdir):
            raise _sp.SocialPostError("REEL_NOT_FOUND", f"Reel '{slug}' not found.", status_code=404)
        if scoped_channel_id:
            mpath = os.path.join(rdir, "metadata.json")
            meta: dict = {}
            if os.path.isfile(mpath):
                try:
                    with open(mpath, "r", encoding="utf-8") as mf:
                        loaded = json.load(mf)
                        if isinstance(loaded, dict):
                            meta = loaded
                except Exception:
                    meta = {}
            reel_cid = _rr._reel_channel_id_from_meta(meta)
            if reel_cid != scoped_channel_id:
                raise ValueError(
                    f"CHANNEL_FORBIDDEN: Scoped key for '{scoped_channel_id}' cannot access reel '{slug}' (channel '{reel_cid}')."
                )
        actor = agent_role or (f"channel:{scoped_channel_id}" if scoped_channel_id else "mohamed")
        if name == "draft_social_post":
            _mcp_require(args, "text")
            payload = {
                "kind": "teaser",
                "platform": str(args.get("platform") or "youtube"),
                "text": args["text"],
            }
            if "cover_file" in args:
                payload["cover_file"] = args["cover_file"]
            if "scheduled_for" in args:
                payload["scheduled_for"] = args["scheduled_for"]
            item = await asyncio.to_thread(_sp.create_social_item, slug, payload, actor=actor, reels_dir=_rr.REELS_BASE)
            return {"status": "ok", "deduplicated": bool(item.get("deduplicated", False)), "item": item}
        if name == "draft_social_comment":
            _mcp_require(args, "text")
            payload = {
                "kind": "comment",
                "platform": str(args.get("platform") or "youtube"),
                "text": args["text"],
            }
            item = await asyncio.to_thread(_sp.create_social_item, slug, payload, actor=actor, reels_dir=_rr.REELS_BASE)
            return {"status": "ok", "deduplicated": bool(item.get("deduplicated", False)), "item": item}
        if name == "list_social_items":
            return await asyncio.to_thread(
                _sp.list_social_items,
                slug,
                kind=args.get("kind"),
                platform=args.get("platform"),
                status=args.get("status"),
                reels_dir=_rr.REELS_BASE,
            )
        if name == "update_social_item":
            _mcp_require(args, "item_id")
            patch = {k: args[k] for k in ("text", "cover_file", "scheduled_for") if k in args}
            item = await asyncio.to_thread(
                _sp.update_social_item, slug, str(args["item_id"]), patch, actor=actor, reels_dir=_rr.REELS_BASE
            )
            return {"status": "ok", "item": item}
        if name == "approve_social_item":
            _mcp_require(args, "item_id")
            item = await asyncio.to_thread(
                _sp.approve_social_item, slug, str(args["item_id"]), actor=actor, reels_dir=_rr.REELS_BASE
            )
            return {"status": "ok", "item": item}
        if name == "cancel_social_item":
            _mcp_require(args, "item_id")
            item = await asyncio.to_thread(
                _sp.cancel_social_item, slug, str(args["item_id"]), actor=actor, reels_dir=_rr.REELS_BASE
            )
            return {"status": "ok", "item": item}
        if name == "post_youtube_comment":
            _mcp_require(args, "item_id")
            iid = str(args["item_id"])
            existing = await asyncio.to_thread(_sp.get_social_item, slug, iid, reels_dir=_rr.REELS_BASE)
            if existing.get("kind") != "comment" or str(existing.get("platform") or "").lower() != "youtube":
                raise _sp.SocialPostError(
                    "ITEM_NOT_YOUTUBE_COMMENT",
                    f"Social item '{iid}' is not a YouTube comment (kind={existing.get('kind')!r}, platform={existing.get('platform')!r}).",
                    status_code=400,
                )
            res = await asyncio.to_thread(
                _sp.send_social_item,
                slug,
                iid,
                actor=actor,
                dry_run=bool(args.get("dry_run", False)),
                reels_dir=_rr.REELS_BASE,
            )
            return {"status": "ok", **res}
        # send_social_item
        _mcp_require(args, "item_id")
        res = await asyncio.to_thread(
            _sp.send_social_item,
            slug,
            str(args["item_id"]),
            actor=actor,
            dry_run=bool(args.get("dry_run", False)),
            reels_dir=_rr.REELS_BASE,
        )
        return {"status": "ok", **res}
    if name == "create_agent_task":
        _mcp_require(args, "title")
        import agent_tasks as _at
        payload = dict(args)
        req_cid = str(payload.get("channel_id") or "").strip().lower()
        if scoped_channel_id:
            if req_cid and req_cid != scoped_channel_id:
                raise ValueError(
                    f"CHANNEL_FORBIDDEN: Scoped key for '{scoped_channel_id}' cannot create tasks for channel '{req_cid}'."
                )
            payload["channel_id"] = scoped_channel_id
        elif header_channel and not req_cid:
            payload["channel_id"] = header_channel
        # Derive actor_role from authenticated API key when present (never trust body spoofing).
        eff_role = (
            _at.normalize_role(agent_role)
            if (agent_role and not str(agent_role).startswith("channel:"))
            else _at.normalize_role(str(args.get("actor_role") or "mohamed"))
        )
        return await asyncio.to_thread(_at.create_task, payload, actor_role=eff_role)
    if name == "list_agent_messages":
        import agent_chat as _ac
        import agent_tasks as _at
        eff_role = (
            _at.normalize_role(agent_role)
            if (agent_role and not str(agent_role).startswith("channel:"))
            else "mohamed"
        )
        return await asyncio.to_thread(
            _ac.list_messages,
            reader_role=eff_role,
            to=args.get("to"),
            unread=bool(args.get("unread", False)),
            channel_id=args.get("channel_id"),
            scoped_channel_id=scoped_channel_id,
            task_id=args.get("task_id"),
            reel_id=args.get("reel_id"),
            since=args.get("since"),
            cursor=args.get("cursor"),
            limit=int(args.get("limit", 50)),
        )
    if name == "send_agent_message":
        _mcp_require(args, "to", "body")
        import agent_chat as _ac
        import agent_tasks as _at
        eff_role = (
            _at.normalize_role(agent_role)
            if (agent_role and not str(agent_role).startswith("channel:"))
            else "mohamed"
        )
        return await asyncio.to_thread(
            _ac.send_message,
            sender_role=eff_role,
            to=str(args["to"]),
            body=str(args["body"]),
            channel_id=args.get("channel_id") or header_channel,
            scoped_channel_id=scoped_channel_id,
            task_id=args.get("task_id"),
            reel_id=args.get("reel_id"),
            reply_to_id=args.get("reply_to_id"),
        )
    if name == "mark_agent_messages_read":
        _mcp_require(args, "message_ids")
        import agent_chat as _ac
        import agent_tasks as _at
        eff_role = (
            _at.normalize_role(agent_role)
            if (agent_role and not str(agent_role).startswith("channel:"))
            else "mohamed"
        )
        return await asyncio.to_thread(
            _ac.mark_messages_read,
            list(args.get("message_ids") or []),
            reader_role=eff_role,
            scoped_channel_id=scoped_channel_id,
        )
    if name == "list_agent_tasks":
        import agent_tasks as _at
        req_cid = str(args.get("channel_id") or "").strip().lower() or None
        if scoped_channel_id and req_cid and req_cid not in ("all", scoped_channel_id):
            raise ValueError(
                f"CHANNEL_FORBIDDEN: Scoped key for '{scoped_channel_id}' cannot list tasks for channel '{req_cid}'."
            )
        return await asyncio.to_thread(
            _at.list_tasks,
            assignee_role=args.get("assignee_role"),
            status=args.get("status"),
            reel_id=args.get("reel_id"),
            channel_id=scoped_channel_id or req_cid,
            since=args.get("since"),
            cursor=args.get("cursor"),
            limit=int(args.get("limit", 50)),
        )
    if name == "get_agent_task":
        _mcp_require(args, "task_id")
        import agent_tasks as _at
        return await asyncio.to_thread(_at.get_task, str(args["task_id"]))
    if name == "claim_agent_task":
        _mcp_require(args, "task_id", "actor_role")
        import agent_tasks as _at
        return await asyncio.to_thread(
            _at.claim_task,
            str(args["task_id"]),
            actor_role=str(args["actor_role"]),
            lease_seconds=int(args.get("lease_seconds") or _at.DEFAULT_LEASE_SECONDS),
        )
    if name == "deliver_agent_task":
        _mcp_require(args, "task_id", "actor_role")
        import agent_tasks as _at
        return await asyncio.to_thread(
            _at.deliver_task,
            str(args["task_id"]),
            actor_role=str(args["actor_role"]),
            script_text=args.get("script_text"),
            deliverables=args.get("deliverables"),
            note=str(args.get("note") or ""),
        )
    if name == "sign_agent_task":
        _mcp_require(args, "task_id", "actor_role", "verdict")
        import agent_tasks as _at
        return await asyncio.to_thread(
            _at.sign_task,
            str(args["task_id"]),
            actor_role=str(args["actor_role"]),
            verdict=str(args["verdict"]),
            version_signed=args.get("version_signed"),
            note=str(args.get("note") or ""),
        )
    if name == "return_agent_task":
        _mcp_require(args, "task_id", "actor_role", "note")
        import agent_tasks as _at
        return await asyncio.to_thread(
            _at.return_task,
            str(args["task_id"]),
            actor_role=str(args["actor_role"]),
            note=str(args["note"]),
            release_claim=bool(args.get("release_claim", False)),
        )
    if name == "append_task_thread":
        _mcp_require(args, "task_id", "actor_role", "text")
        import agent_tasks as _at
        return await asyncio.to_thread(
            _at.append_thread,
            str(args["task_id"]),
            actor_role=str(args["actor_role"]),
            text=str(args["text"]),
            kind=str(args.get("kind") or "note"),
            attach_to_tester_reviews=bool(args.get("attach_to_tester_reviews", False)),
            reels_dir=_rr.REELS_BASE,
        )
    if name == "update_recommendation_status":
        _mcp_require(args, "reel_id", "review_id", "item_index", "status")
        import tester_reviews as _tr
        slug = _rr._sanitize_reel_id(str(args["reel_id"]))
        item = await asyncio.to_thread(
            _tr.update_recommendation_status,
            slug,
            str(args["review_id"]),
            int(args["item_index"]),
            str(args["status"]),
            decided_by=str(args.get("decided_by") or ""),
            reels_dir=_rr.REELS_BASE,
        )
        return {"status": "ok", "recommendation": item}
    if name == "preview_motion_stills":
        _mcp_require(args, "reel_id")
        times = [float(x) for x in args["times"]] if isinstance(args.get("times"), list) else None
        scale = float(args.get("scale", 0.5))
        candidate_plan = args.get("plan") if isinstance(args.get("plan"), dict) else None
        return await asyncio.to_thread(
            _rr._preview_motion_stills_sync,
            str(args["reel_id"]),
            times,
            max(0.25, min(1.0, scale)),
            candidate_plan,
        )
    if name == "update_bgm_metadata":
        _mcp_require(args, "filename")
        updates = {k: args[k] for k in bgm_catalog.PRESERVE_FIELDS if k in args}
        try:
            updated = await asyncio.to_thread(bgm_catalog.update_track_metadata, str(args["filename"]), updates)
            return {"status": "ok", "track": updated}
        except FileNotFoundError as exc:
            raise ValueError(str(exc)) from exc
    if name == "preview_bgm_audio":
        _mcp_require(args, "filename")
        import subprocess
        fname = os.path.basename(str(args["filename"]))
        fpath = os.path.join(_rr.BGM_DIR, fname)
        if not os.path.isfile(fpath):
            raise ValueError(f"BGM track not found: {fname}")
        start_s = max(0.0, float(args.get("start_sec") or 0.0))
        dur_s = max(1.0, min(30.0, float(args.get("duration_sec") or 12.0)))
        ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        proc = await asyncio.to_thread(
            subprocess.run,
            [ffmpeg, "-v", "error", "-ss", f"{start_s:.2f}", "-t", f"{dur_s:.2f}", "-i", fpath, "-ac", "1", "-ar", "22050", "-b:a", "64k", "-f", "mp3", "-"],
            capture_output=True,
            timeout=30,
        )
        if proc.returncode != 0 or not proc.stdout:
            raise RuntimeError(f"Failed to encode BGM preview: {(proc.stderr or b'').decode('utf-8', 'replace')[:300]}")
        b64 = base64.b64encode(proc.stdout).decode("ascii")
        return {
            "filename": fname,
            "start_sec": start_s,
            "duration_sec": dur_s,
            "mime_type": "audio/mpeg",
            "size_bytes": len(proc.stdout),
            "audio_base64": b64,
            "data_uri": f"data:audio/mpeg;base64,{b64}",
            "track": await asyncio.to_thread(bgm_catalog.get_track, fname),
        }
    if name == "list_reels":
        fmt = args.get("format")
        if fmt == "all":
            fmt = None
        req_cid = str(args.get("channel_id") or "").strip().lower() or None
        if scoped_channel_id and req_cid and req_cid not in ("all", scoped_channel_id):
            raise ValueError(f"CHANNEL_FORBIDDEN: Scoped key for '{scoped_channel_id}' cannot list channel '{req_cid}'.")
        return await api_list_reels(
            format=fmt,
            status=args.get("status"),
            editor=args.get("editor"),
            channel_id=scoped_channel_id or req_cid,
        )
    if name == "create_reel":
        return _mcp_create_reel(
            args,
            header_editor=header_editor,
            header_channel=header_channel,
            scoped_channel_id=scoped_channel_id,
        )
    if name == "get_reel":
        _mcp_require(args, "reel_id")
        return await api_get_reel(args["reel_id"])
    if name == "get_reel_brief":
        _mcp_require(args, "reel_id")
        return await asyncio.to_thread(_brief_payload, _sanitize_reel_id(args["reel_id"]))
    if name == "preview_reel_plan":
        _mcp_require(args, "reel_id")
        plan_obj = args.get("plan")
        return await _preview_payload(
            _sanitize_reel_id(args["reel_id"]),
            plan_obj if isinstance(plan_obj, dict) else None,
            args.get("at") if isinstance(args.get("at"), list) else None,
            args.get("frames") if isinstance(args.get("frames"), list) else None,
            float(args.get("scale") or 0.5),
        )
    if name == "validate_reel_plan":
        _mcp_require(args, "reel_id")
        plan = args.get("plan")
        if not isinstance(plan, dict):
            raise ValueError("plan must be a JSON object")
        return _validate_plan_payload(_sanitize_reel_id(args["reel_id"]), plan)
    if name == "get_edit_plan":
        _mcp_require(args, "reel_id")
        return await api_get_edit_plan(args["reel_id"])
    if name == "upload_edit_plan":
        _mcp_require(args, "reel_id")
        plan = args.get("plan")
        if not isinstance(plan, dict):
            raise ValueError("plan must be a JSON object")
        slug = _sanitize_reel_id(args["reel_id"])
        _assert_reel_unlocked(slug)
        try:
            fmt = _load_meta(slug).get("format") or "reel"
        except Exception:
            fmt = "reel"
        aspect_error = _plan_aspect_error(plan, fmt)
        if aspect_error:
            return aspect_error
        card_error = _plan_card_over_asset_error(plan)
        if card_error:
            return card_error
        overlay_error = _plan_scene_overlay_error(plan)
        if overlay_error:
            return overlay_error
        return _save_edit_plan_obj(slug, plan)
    if name in ("upload_reel_cover", "upload_reel_thumb", "upload_reel_post"):
        _mcp_require(args, "reel_id", "image_base64")
        return await asyncio.to_thread(
            _mcp_upload_image,
            _sanitize_reel_id(args["reel_id"]),
            "cover",
            str(args["image_base64"]),
        )
    if name == "upload_reel_broll":
        _mcp_require(args, "reel_id")
        return await asyncio.to_thread(
            _mcp_upload_broll,
            _sanitize_reel_id(args["reel_id"]),
            args.get("name"),
            args.get("ext"),
            args.get("data_base64"),
            args.get("file_path"),
            args.get("url"),
            args.get("api_key"),
        )
    if name == "list_reel_brolls":
        _mcp_require(args, "reel_id")
        slug = _sanitize_reel_id(args["reel_id"])
        items = await asyncio.to_thread(_list_reel_brolls, slug)
        return {"status": "ok", "reel_id": slug, "count": len(items), "brolls": items}
    if name == "delete_reel":
        _mcp_require(args, "reel_id")
        slug = _sanitize_reel_id(args["reel_id"])
        rdir = _rr._reel_dir(slug)
        if not os.path.isdir(rdir):
            raise ValueError(f"Reel '{slug}' not found.")
        if _rr._is_reel_locked(slug):
            raise ValueError(f"Reel '{slug}' is locked (all enabled platforms published) and cannot be deleted.")
        meta = _rr._load_meta(slug)
        if scoped_channel_id and meta.get("channel_id") and meta.get("channel_id") != scoped_channel_id:
            raise ValueError(f"Scoped key for channel '{scoped_channel_id}' cannot delete reel in channel '{meta.get('channel_id')}'.")
        if args.get("confirm") is not True:
            return {
                "dry_run": True,
                "confirm_required": True,
                "reel_id": slug,
                "title": meta.get("title", slug),
                "channel_id": meta.get("channel_id", ""),
                "status": meta.get("status", ""),
                "error": "Confirmation required: resend with confirm=true to permanently delete this reel.",
            }
        import shutil as _shutil
        await asyncio.to_thread(_shutil.rmtree, rdir)
        return {"status": "deleted", "reel_id": slug, "channel_id": meta.get("channel_id", "")}
    if name == "delete_reel_broll":
        _mcp_require(args, "reel_id", "filename")
        slug = _sanitize_reel_id(args["reel_id"])
        return await asyncio.to_thread(_delete_reel_broll, slug, str(args["filename"]))
    if name in ("build_reel_plan", "build_reel_scaffold"):
        _mcp_require(args, "reel_id")
        slug = _sanitize_reel_id(args["reel_id"])
        raw_count = args.get("scene_count")
        try:
            scene_count = int(raw_count) if raw_count not in (None, "") else None
        except Exception:
            scene_count = None
        return await _enqueue_auto_plan(
            slug,
            scene_count=scene_count,
            force=bool(args.get("force", False)),
            bg_src=args.get("background_source"),
            bg_prompt=args.get("bg_prompt"),
            wait=bool(args.get("wait", False)),
        )
    if name == "render_reel":
        _mcp_require(args, "reel_id")
        review_mode = str(args.get("review") or "require").strip().lower()
        if review_mode not in ("require", "skip"):
            raise ValueError("review must be 'require' or 'skip'")
        return await _render_reel_impl(
            args["reel_id"], review_mode, bool(args.get("force", False)),
            auto_plan=bool(args.get("auto_plan", True)),
        )
    if name == "publish_reel":
        _mcp_require(args, "reel_id")
        raw_p = args.get("platforms")
        plist = None
        if isinstance(raw_p, list) and raw_p:
            plist = [str(x).strip().lower() for x in raw_p if str(x).strip()]
        elif isinstance(raw_p, str) and raw_p.strip() and raw_p.strip().lower() != "all":
            plist = [x.strip().lower() for x in raw_p.split(",") if x.strip()]
        return await _publish_reel_impl(
            args["reel_id"],
            plist,
            force=bool(args.get("force", False)),
            async_mode=bool(args.get("async", True)),
            expected_channel_id=args.get("expected_channel_id") or scoped_channel_id,
        )
    if name == "schedule_reel":
        _mcp_require(args, "reel_id", "scheduled_at")
        raw_p = args.get("platforms")
        plist = None
        if isinstance(raw_p, list) and raw_p:
            plist = [str(x).strip().lower() for x in raw_p if str(x).strip()]
        elif isinstance(raw_p, str) and raw_p.strip() and raw_p.strip().lower() != "all":
            plist = [x.strip().lower() for x in raw_p.split(",") if x.strip()]
        return await _publish_reel_impl(
            args["reel_id"],
            plist,
            force=bool(args.get("force", False)),
            async_mode=bool(args.get("async", True)),
            expected_channel_id=args.get("expected_channel_id") or scoped_channel_id,
            scheduled_at=str(args.get("scheduled_at") or "").strip(),
        )
    if name == "reset_reel":
        _mcp_require(args, "reel_id")
        slug = _sanitize_reel_id(args["reel_id"])
        keep_list = _normalize_reset_keep(args.get("keep"))
        archive = bool(args.get("archive", True))
        confirm = args.get("confirm") is True
        if not confirm:
            manifest = await asyncio.to_thread(_collect_reset_plan, slug, keep_list)
            return {
                "dry_run": True,
                "confirm_required": True,
                "archive": archive,
                "error": "Confirmation required: resend with confirm=true to execute reset.",
                "manifest": manifest,
            }
        return await asyncio.to_thread(_execute_reel_reset_sync, slug, keep_list, archive)
    if name == "restore_reel":
        _mcp_require(args, "reel_id", "reset_id")
        slug = _sanitize_reel_id(args["reel_id"])
        files = args.get("files") if isinstance(args.get("files"), list) else None
        return await asyncio.to_thread(_restore_reel_sync, slug, str(args["reset_id"]), files)
    if name == "list_reset_files":
        _mcp_require(args, "reel_id", "reset_id")
        slug = _sanitize_reel_id(args["reel_id"])
        return await asyncio.to_thread(_list_reset_files_sync, slug, str(args["reset_id"]))
    if name == "read_reset_file":
        _mcp_require(args, "reel_id", "reset_id", "path")
        slug = _sanitize_reel_id(args["reel_id"])
        return await asyncio.to_thread(_read_reset_file_sync, slug, str(args["reset_id"]), str(args["path"]))
    if name == "review_reel":
        _mcp_require(args, "reel_id")
        return await asyncio.to_thread(
            reel_review.run_review,
            _sanitize_reel_id(args["reel_id"]),
            bool(args.get("strict", False)),
        )
    if name == "get_queue":
        return await api_get_queue()
    if name == "cancel_job":
        _mcp_require(args, "job_id")
        return await api_cancel_queue_job(str(args["job_id"]))
    raise KeyError(f"Unknown tool: {name}")


MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
    "2026-07-28",
)


def _mcp_origin_forbidden(request: Request) -> Optional[Response]:
    """Reject cross-origin browser requests (MCP DNS-rebinding protection)."""
    origin = (request.headers.get("origin") or "").strip()
    if not origin:
        return None
    allowed = {
        value.strip().rstrip("/")
        for value in (os.environ.get("REELS_ALLOWED_ORIGINS") or "").split(",")
        if value.strip()
    }
    try:
        origin_host = (urlparse(origin).hostname or "").lower()
    except Exception:
        origin_host = ""
    host_header = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    request_host = host_header.split(",")[0].split(":")[0].strip().lower()
    if origin.rstrip("/") in allowed or (origin_host and origin_host == request_host):
        return None
    return Response(
        content=json.dumps({
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Forbidden origin"},
        }),
        status_code=403,
        media_type="application/json",
    )


def _mcp_version_error(request: Request) -> Optional[Response]:
    """Reject unsupported MCP-Protocol-Version values (Streamable HTTP spec)."""
    version = (request.headers.get("mcp-protocol-version") or "").strip()
    if version and version not in MCP_SUPPORTED_PROTOCOL_VERSIONS:
        return Response(
            content=json.dumps({
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": f"Unsupported MCP-Protocol-Version: {version}"},
            }),
            status_code=400,
            media_type="application/json",
        )
    return None


def _mcp_rpc_error(req_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


async def _mcp_handle_message(
    message: Any,
    header_editor: Optional[str] = None,
    header_channel: Optional[str] = None,
    scoped_channel_id: Optional[str] = None,
    agent_role: Optional[str] = None,
    api_key_info: Optional[dict] = None,
) -> Optional[dict]:
    """Handle one JSON-RPC message. Returns None for notifications/client responses."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _mcp_rpc_error(None, -32600, "Invalid Request")

    method = message.get("method")
    req_id = message.get("id")

    # Client responses (e.g. sampling/elicitation results) need no reply.
    if method is None:
        return None
    # Notifications (notifications/initialized, notifications/cancelled, ...) get 202.
    # Tolerate a stray id from non-compliant clients.
    if isinstance(method, str) and method.startswith("notifications/"):
        return None
    if "id" not in message:
        return None
    if not isinstance(method, str):
        return _mcp_rpc_error(req_id, -32600, "Invalid Request")

    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _mcp_rpc_error(req_id, -32602, "Invalid params")

    if method == "initialize":
        requested = str(params.get("protocolVersion") or "").strip()
        version = requested if requested in MCP_SUPPORTED_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "reels-studio-mcp", "version": _rr_version()},
                "instructions": (
                    "Always identify your agent/client in the 'editor' field when calling create_reel "
                    "(or send the X-Reel-Editor HTTP header). Always specify the target 'channel_id' on create_reel "
                    "(or send X-Reel-Channel / use a channel-scoped API key). Call list_channels first to see "
                    "configured channels, languages, audiences, and enabled publishing platforms. "
                    "For agent coordination, use the Agent Chat tools (list_agent_messages, send_agent_message, "
                    "mark_agent_messages_read) alongside Agent Tasks (queue first, then chat on staggered Cairo "
                    "schedule: gemini :00/:30, muse :05/:35, instinct :10/:40). Agent role 'voice' was renamed to "
                    "'instinct' (task kind 'voice' unchanged). Use unified scoped rsk_* API keys with "
                    "explicit channels and scopes configured in Studio Settings. "
                    "Call server_capabilities for the full Agent Chat & Agent Tasks schema."
                ),
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS_SPEC}}

    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not tool_name:
            return _mcp_rpc_error(req_id, -32602, "Missing tool name")
        if not isinstance(tool_args, dict):
            return _mcp_rpc_error(req_id, -32602, "Tool arguments must be an object")

        try:
            out = await _dispatch_mcp_tool(
                tool_name,
                tool_args,
                header_editor=header_editor,
                header_channel=header_channel,
                scoped_channel_id=scoped_channel_id,
                agent_role=agent_role,
                api_key_info=api_key_info,
            )
        except KeyError as exc:
            return _mcp_rpc_error(req_id, -32602, str(exc.args[0]))
        except ValueError as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                },
            }
        except Exception as exc:
            err_payload = exc.to_dict() if hasattr(exc, "to_dict") and callable(exc.to_dict) else {"error": str(exc)}
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(err_payload, ensure_ascii=False)}],
                    "isError": True,
                },
            }

        if isinstance(out, Response):
            text = out.body.decode("utf-8", errors="replace")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}], "isError": out.status_code >= 400},
            }
        is_error = isinstance(out, dict) and set(out.keys()) == {"error"}
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                "isError": is_error,
            },
        }

    return _mcp_rpc_error(req_id, -32601, f"Method not found: {method}")


def _rr_version() -> str:
    try:
        from reels_capabilities import STUDIO_VERSION
        return str(STUDIO_VERSION)
    except Exception:
        return "0.0"


def _mcp_server_info_payload(request: Request):
    for guard in (_mcp_origin_forbidden(request), _mcp_version_error(request)):
        if guard is not None:
            return guard
    # MCP clients open the optional server->client SSE stream with this GET.
    # This server is POST-only, so the spec requires 405 (not a JSON body).
    # Also return 405 to JSON-accepting clients so they never try to parse the
    # human-readable info document as a JSON-RPC message.
    accept = (request.headers.get("accept") or "").lower()
    if "text/event-stream" in accept or "application/json" in accept:
        return Response(status_code=405, headers={"Allow": "POST"})
    return {
        "name": "reels-studio-mcp",
        "version": _rr_version(),
        "transport": "streamable-http (POST-only)",
        "protocol_versions": list(MCP_SUPPORTED_PROTOCOL_VERSIONS),
        "endpoint": "/reels/mcp",
        "auth": "REELS_API_KEY via Authorization: Bearer <key> or X-Api-Key: <key>",
        "editor_attribution": "Pass 'editor' on create_reel (required for new reels) or X-Reel-Editor HTTP header; filter with list_reels(editor=...).",
        "visual_aspect_policy": SERVER_CAPABILITIES.get("visual_aspect_policy"),
        "mcp_image_upload": SERVER_CAPABILITIES.get("mcp_image_upload"),
        "tools": [t["name"] for t in MCP_TOOLS_SPEC],
    }


@router.post("/reels/mcp")
async def mcp_jsonrpc_endpoint(request: Request):
    for guard in (_mcp_origin_forbidden(request), _mcp_version_error(request)):
        if guard is not None:
            return guard

    try:
        payload = await request.json()
    except Exception:
        return Response(
            content=json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}),
            status_code=400,
            media_type="application/json",
        )

    header_editor = (request.headers.get("X-Reel-Editor") or request.headers.get("X-Editor") or "").strip() or None
    header_channel = (request.headers.get("X-Reel-Channel") or request.headers.get("X-Channel-Id") or "").strip().lower() or None
    req_state = getattr(request, "state", None)
    scoped_channel_id = str(getattr(req_state, "scoped_channel_id", "") or "").strip().lower() or None
    agent_role = str(getattr(req_state, "agent_role", "") or "").strip().lower() or None
    api_key_info = getattr(req_state, "api_key_info", None)

    if isinstance(payload, list):
        if not payload:
            return Response(
                content=json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}),
                status_code=400,
                media_type="application/json",
            )
        responses = [
            out
            for out in [
                await _mcp_handle_message(
                    m,
                    header_editor=header_editor,
                    header_channel=header_channel,
                    scoped_channel_id=scoped_channel_id,
                    agent_role=agent_role,
                    api_key_info=api_key_info,
                )
                for m in payload
            ]
            if out is not None
        ]
        if not responses:
            return Response(status_code=202)
        return Response(content=json.dumps(responses, ensure_ascii=False), media_type="application/json")

    out = await _mcp_handle_message(
        payload,
        header_editor=header_editor,
        header_channel=header_channel,
        scoped_channel_id=scoped_channel_id,
        agent_role=agent_role,
        api_key_info=api_key_info,
    )
    if out is None:
        return Response(status_code=202)
    return Response(content=json.dumps(out, ensure_ascii=False), media_type="application/json")


# ---------------------------------------------------------------- Flow JSON
@router.get("/reels/api/flow-json/guide")
async def flow_json_guide():
    """Canonical Flow JSON prompt guide (same payload as the MCP tool)."""
    import flow_json_prompt as _fj
    return JSONResponse(_fj.guide_payload())


@router.post("/reels/api/flow-json/validate")
async def flow_json_validate(request: Request):
    """Validate a Flow JSON prompt before spending a generation."""
    import flow_json_prompt as _fj
    try:
        body = await request.json()
    except Exception:
        body = {}
    prompt = body.get("prompt") if isinstance(body, dict) else None
    res = _fj.validate_flow_json_prompt(prompt)
    return JSONResponse({"ok": bool(res.get("valid")), **res})


@router.post("/reels/api/flow-json/build")
async def flow_json_build(request: Request):
    """Build a band-compliant Flow JSON plate prompt."""
    import flow_json_prompt as _fj
    try:
        body = await request.json()
    except Exception:
        body = {}
    body = body if isinstance(body, dict) else {}
    prompt = _fj.build_flow_json_prompt(
        str(body.get("schema") or "B"),
        title=str(body.get("title") or ""),
        cta=str(body.get("cta") or ""),
        subject=str(body.get("subject") or ""),
        ground=str(body.get("ground") or ""),
        sky=str(body.get("sky") or ""),
    )
    return JSONResponse({"ok": True, "prompt": prompt,
                         "validation": _fj.validate_flow_json_prompt(prompt)})
