#!/usr/bin/env python3
"""
Builds /home/ubuntu/reels-studio-kit/catalog/agent-catalog.json containing 1,135+ modular snippets
across all integrated libraries:
  - remotion_families (1,000 templates across 100 modular files / 61 categories)
  - rve_templates (81 ReactVideoEditor modular .tsx components)
  - stickman_studio (25 story templates + 59 poses + 18 style packs)
  - motion_copy (10 GSAP/SVG recipes)
  - vfx_webgl (3 @vfx-js/core shaders)
  - viedit_core (16 native Remotion motionOverlays[])
"""

import json
import os
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CAT_DIR = os.path.join(BASE_DIR, "catalog")
RVE_DIR = os.path.join(BASE_DIR, "viedit", "src", "remotion", "snippets", "rve")
RAW_1000_PATH = os.path.join(CAT_DIR, "remotion_1000_raw.json")
GUIDANCE_PATH = os.path.join(CAT_DIR, "remotion_category_guidance.json")
OUT_PATH = os.path.join(CAT_DIR, "agent-catalog.json")

sys.path.insert(0, BASE_DIR)
import stickman_bridge


def _humanize(val: str) -> str:
    return " ".join(w.capitalize() for w in val.replace("-", " ").replace("_", " ").split())


RVE_META_OVERRIDES = {
    "area-chart": ("Data Viz", "Animated smooth SVG area chart rising left-to-right; supports custom `data:[{x,y,label}]`.", ["data", "transparent", "bgColor"]),
    "line-chart": ("Data Viz", "Animated stroke-draw line chart tracing trend progression over time; supports custom `data`.", ["data", "transparent", "bgColor"]),
    "pie-chart": ("Data Viz", "Animated radial pie chart with legend percentages; supports custom `segments:[{label,value,color}]`.", ["segments", "transparent", "bgColor"]),
    "donut-chart": ("Data Viz", "Animated hollow ring donut chart with center total counter; supports `segments`.", ["segments", "transparent", "bgColor"]),
    "comparison-chart": ("Data Viz", "Side-by-side animated vertical bar comparison ('Before vs After'); supports `beforeLabel`, `beforeValue`, `afterLabel`, `afterValue`.", ["beforeLabel", "beforeValue", "afterLabel", "afterValue", "transparent"]),
    "chart-animation": ("Data Viz", "Multi-series bar/point animated chart for comparative metrics.", ["data", "transparent", "bgColor"]),
    "circular-progress": ("Data Viz", "Pulsing rotating circular progress ring with percentage ticker.", ["transparent", "bgColor"]),
    "progress-bars": ("Data Viz", "Staggered horizontal meter bars revealing skills, factors, or allocations.", ["transparent", "bgColor"]),
    "progress-steps": ("Sequence", "Connected multi-step horizontal milestone stepper; supports `title` and `items[]`.", ["title", "items", "transparent"]),
    "animated-list": ("Sequence", "Staggered slide-in list of key takeaways or steps.", ["transparent", "bgColor"]),
    "stat-counter": ("Data Viz", "Spring-popping numeric counter card with animated roll-up; supports `value`.", ["value", "transparent", "bgColor"]),
    "quote-card": ("Editorial", "Dramatic quote card with opening glyph, fading body, and sliding attribution.", ["transparent", "bgColor"]),
    "chapter-title": ("Editorial", "Centered section chapter break with hairline divider rules.", ["transparent", "bgColor"]),
    "cinematic-title-intro": ("Editorial", "Feature-film style spring title entrance with glowing underline.", ["transparent", "bgColor"]),
    "lower-third": ("Editorial", "Broadcast speaker/topic lower-third nameplate bar sliding cleanly from the edge.", ["transparent", "bgColor"]),
    "text-highlight": ("Kinetic Type", "Sequential marker highlighter sweeping word-by-word; supports `text` or `items[]`.", ["text", "items", "transparent"]),
    "title-split": ("Kinetic Type", "Two-part hollow/solid split headline snapping together (`title`, `subtitle`).", ["title", "subtitle", "transparent"]),
    "typewriter-subtitle": ("Kinetic Type", "Crisp character-by-character typewriter reveal with blinking cursor.", ["transparent", "bgColor"]),
    "animated-text": ("Kinetic Type", "Per-character spring rotation and drop-in typographic animation.", ["transparent", "bgColor"]),
    "bounce-text": ("Kinetic Type", "Springy banner card with slide-in `title` and delayed `subtitle`.", ["title", "subtitle", "transparent"]),
    "bubble-pop-text": ("Kinetic Type", "Playful elastic bubble letter pop sequence.", ["transparent", "bgColor"]),
    "floating-bubble-text": ("Kinetic Type", "Hovering iridescent-border badge with floating sine oscillation (`text` / `title`).", ["text", "title", "transparent"]),
    "popping-text": ("Kinetic Type", "Multi-color letter pop punch for energetic exclamation words.", ["transparent", "bgColor"]),
    "pulsing-text": ("Kinetic Type", "Rhythmic per-character glow and scale pulse.", ["transparent", "bgColor"]),
    "slide-text": ("Kinetic Type", "Clean horizontal spring entrance text block.", ["transparent", "bgColor"]),
    "glitch-text": ("Kinetic Type", "RGB chromatic separation digital glitch headline.", ["transparent", "bgColor"]),
    "countdown-timer": ("Timers", "Rhythmic 5-4-3-2-1-GO sprint countdown sequence.", ["transparent", "bgColor"]),
    "end-card": ("CTA", "Outro showcase card with spring glow and interactive call-to-action button.", ["transparent", "bgColor"]),
    "subscribe-reminder": ("CTA", "Spring-up bell + subscribe reminder bar for mid-roll or outro hooks.", ["transparent", "bgColor"]),
    "notification-pop": ("UI / Social", "Cascading iOS/Android style notification banners sliding in sequentially.", ["transparent", "bgColor"]),
    "card-flip": ("Visual Container", "3D CSS perspective `rotateY` double-sided card reveal.", ["transparent", "bgColor"]),
    "liquid-wave": ("Backdrop / Nature", "Continuously undulating SVG ocean/liquid sine wave fill (`primaryColor`, `accentColor`, `transparent`).", ["primaryColor", "accentColor", "transparent"]),
    "sound-wave": ("Audio / Pulse", "Synchronized multi-bar audio equalizer reacting smoothly over time.", ["transparent", "bgColor"]),
    "bokeh-circles": ("Backdrop", "Soft floating circular bokeh lights for atmospheric layering.", ["transparent", "bgColor"]),
    "starfield": ("Backdrop", "Deep space radial moving starfield travel plate.", ["transparent", "bgColor"]),
    "particle-explosion": ("Effects", "Radial celebratory burst of particles spreading outward.", ["transparent", "bgColor"]),
    "matrix-rain": ("Backdrop / Tech", "Falling green cascading character streams for cyber/tech beats.", ["transparent", "bgColor"]),
    "polaroid-frame": ("Photo Showcase", "Classic tilted instant-photo Polaroid card entrance.", ["transparent", "bgColor"]),
    "photo-stack": ("Photo Showcase", "Stacked physical photo album fanning across the frame.", ["transparent", "bgColor"]),
    "gallery-grid": ("Photo Showcase", "Multi-tile responsive photo mosaic entrance.", ["transparent", "bgColor"]),
    "masonry-gallery": ("Photo Showcase", "Staggered variable-height collage showcase.", ["transparent", "bgColor"]),
    "image-carousel": ("Photo Showcase", "Horizontal sliding photo reel strip.", ["transparent", "bgColor"]),
    "image-comparison-slider": ("Comparison", "Animated before/after split reveal slider.", ["transparent", "bgColor"]),
    "rotating-carousel": ("Photo Showcase", "3D orbital carousel spinning showcase panels in depth.", ["transparent", "bgColor"]),
    "split-screen": ("Comparison", "Dual vertical split composition separating contrasting subjects.", ["transparent", "bgColor"]),
    "spotlight-reveal": ("Effects", "Circular sweeping spotlight revealing dark stage content.", ["transparent", "bgColor"]),
    "vignette-pulse": ("Effects", "Breathing radial optical frame accent.", ["transparent", "bgColor"]),
    "film-burn": ("Effects / Transition", "Warm organic analog film light-leak burn pass.", ["transparent", "bgColor"]),
    "noise-grain": ("Effects", "Subtle dynamic analog film texture overlay.", ["transparent", "bgColor"]),
    "camera-shake": ("Camera / Action", "Organic multi-axis kinetic impact tremble container.", ["transparent", "bgColor"]),
    "whip-pan": ("Transition", "Directional high-velocity motion blur pan sweep.", ["transparent", "bgColor"]),
    "clock-wipe": ("Transition", "Radial SVG clock sweep transition mask.", ["transparent", "bgColor"]),
    "iris-transition": ("Transition", "Expanding circular iris shutter reveal.", ["transparent", "bgColor"]),
    "blinds-transition": ("Transition", "Venetian vertical slatted wipe reveal.", ["transparent", "bgColor"]),
    "pixel-transition": ("Transition", "Mosaic grid block reveal.", ["transparent", "bgColor"]),
    "morph-transition": ("Transition", "Fluid geometric morph cross-cut.", ["transparent", "bgColor"]),
    "parallax-pan": ("Photo Motion", "Smooth multi-axis panning on `imageUrl` photo.", ["imageUrl", "direction", "scale"]),
    "zoom-pulse": ("Photo Motion", "Rhythmic breathing zoom in/out on `imageUrl` photo.", ["imageUrl", "minScale", "maxScale"]),
}


def build_catalog() -> dict:
    raw_1000 = json.load(open(RAW_1000_PATH, encoding="utf-8"))
    guidance_map = json.load(open(GUIDANCE_PATH, encoding="utf-8"))

    snippets = []

    # 1. 1,000 Remotion Families snippets
    for entry in raw_1000:
        cat = entry["category"]
        guide = guidance_map.get(cat) or {
            "role": f"Reusable {_humanize(cat)} Remotion motion composition.",
            "uses": [f"{_humanize(cat)} explainer scenes", "short-form educational reels"],
            "sequence": "Enter subject, animate primary metric or diagram clearly, hold for readability, hand off cleanly.",
            "composability": ["editorial-headlines", "lower-thirds", "outro-endcards"],
            "handoff": "Maintain cohesive palette across scenes.",
            "constraints": ["Keep Arabic headlines concise; test readability on 9:16 portrait stageMode."],
        }
        dprops = entry.get("defaultProps") or {}
        modifiable = [k for k in dprops.keys() if k != "variant"]
        snippets.append({
            "id": entry["id"],
            "library": "remotion_families",
            "render_mode": "native_snippet",
            "title": entry["title"],
            "category": cat,
            "tags": entry.get("tags") or [],
            "description": entry.get("description") or guide["role"],
            "visual_role": guide["role"],
            "best_uses": guide["uses"],
            "sequence": guide["sequence"],
            "composability": guide["composability"],
            "constraints": guide["constraints"],
            "defaultProps": dprops,
            "modifiable_props": modifiable,
            "native_resolution": f"{entry.get('width', 1920)}x{entry.get('height', 1080)}",
            "recommended_stage_modes": ["cutout-floating", "parchment-card", "dark-card", "fullscreen"],
        })

    # 2. 81 ReactVideoEditor modular .tsx components
    for fn in sorted(os.listdir(RVE_DIR)):
        if not fn.endswith(".tsx"):
            continue
        slug = fn[:-4]
        sid = f"rve-{slug}"
        meta = RVE_META_OVERRIDES.get(slug)
        if meta:
            subcat, desc, mod_props = meta
        else:
            subcat = "RVE Motion"
            desc = f"Modular ReactVideoEditor '{_humanize(slug)}' Remotion motion component."
            mod_props = ["transparent", "bgColor", "fontFamily"]
        cat_slug = "rve-" + subcat.lower().replace(" / ", "-").replace(" ", "-")
        tags = list(dict.fromkeys([slug, *slug.split("-"), *subcat.lower().replace("/", " ").split(), "rve", "remotion"]))
        snippets.append({
            "id": sid,
            "library": "rve_templates",
            "render_mode": "native_snippet",
            "title": f"RVE: {_humanize(slug)}",
            "category": cat_slug,
            "tags": tags,
            "description": desc,
            "visual_role": desc,
            "best_uses": [f"{subcat} beat inside reels or long-form videos", "transparent overlay or standalone visual plate"],
            "sequence": "Animates deterministically from frame 0 via Remotion spring/interpolate; supports `transparent:true`.",
            "composability": ["remotion_families", "stickman_studio", "captions"],
            "constraints": ["Pass `transparent: true` when layering above parchment paper or Google Flow B-rolls."],
            "defaultProps": {"transparent": True},
            "modifiable_props": mod_props,
            "native_resolution": "1080x1920 / responsive",
            "recommended_stage_modes": ["cutout-floating", "fullscreen", "parchment-card", "dark-card"],
        })

    # 3. 25 Stickman-Studio story templates + pose/style reference
    stk = stickman_bridge.list_stickman_catalog()
    for t in stk["templates"]:
        tkey = t["template_key"]
        kws = [str(k) for k in t.get("keywords") or []]
        actions = [str(a) for a in t.get("actions") or []]
        objs = [str(o) for o in t.get("objects") or []]
        desc = (
            f"Multi-character procedural stickman vector animation ({t['background']} scene, {t['camera']} camera, "
            f"emotion {t['emotion']}). Actions: {', '.join(actions) or 'expressive acting'}; Props: {', '.join(objs) or 'none'}."
        )
        snippets.append({
            "id": t["id"],
            "library": "stickman_studio",
            "render_mode": "procedural_scene",
            "engine": "stickman_studio",
            "title": f"Stickman: {_humanize(tkey)}",
            "category": "stickman-storytelling",
            "tags": list(dict.fromkeys(["stickman", "character", "story", tkey.lower(), *kws, *[a.lower() for a in actions], *[o.lower() for o in objs]])),
            "description": desc,
            "visual_role": f"Illustrated stickman storytelling scene matching beats about: {', '.join(kws[:6]) or _humanize(tkey)}.",
            "best_uses": [f"Visualizing '{k}'" for k in kws[:4]] or ["Human behavior / psychology / everyday reaction beat"],
            "sequence": "Render first via POST /reels/api/{reel_id}/scenes/render (or MCP render_procedural_scene) -> outputs MP4 into work/brolls/ and attach in brolls[].",
            "composability": ["remotion_families", "rve_templates"],
            "constraints": [f"Supports style_pack='parchment_ink' + 17 other styles and 59 actions ({', '.join(stk['poses'][:10])}...)."],
            "defaultProps": {"template_key": tkey, "style_pack": "parchment_ink", "narration": "", "camera": t["camera"], "background": t["background"]},
            "modifiable_props": ["narration", "style_pack", "background", "camera", "emotion", "characters", "objects"],
            "native_resolution": "1080x1920 or 1920x1080",
            "recommended_stage_modes": ["brolls[] fullscreen"],
        })

    # 4. 10 Viedit Motion-Copy recipes & 3 VFX WebGL Shaders
    mc_recipes = [
        ("mc-whip-blur", "Motion-Copy: Whip Directional Blur", "High-velocity horizontal whip-in headline with wide SVG feGaussianBlur trail.", ["hook", "kinetic", "fast", "whip", "headline"]),
        ("mc-morph-orbit", "Motion-Copy: Orbital Shape Morph", "Circle -> Squircle -> Star smooth 4-cubic Bezier morphing behind orbital hero copy.", ["morph", "concept", "transform", "abstract"]),
        ("mc-node-journey", "Motion-Copy: Camera Ride Node Journey", "Virtual camera pans across connected dotted waypoints along a cause-and-effect path.", ["journey", "pathway", "brain", "signal", "steps", "map"]),
        ("mc-blobs-reveal", "Motion-Copy: Arabic Blobs Clip Reveal", "Ink/paint blobs sweep aside revealing Arabic headline without breaking cursive ligatures.", ["arabic", "reveal", "editorial", "paint"]),
        ("mc-glass-card", "Motion-Copy: Frosted Glass KPI Card", "Conic-gradient luminous rim glass card displaying an animated metric and progress bar.", ["stat", "kpi", "metric", "card"]),
        ("mc-word-bars", "Motion-Copy: Kinetic Word Bars", "Sequential highlighted typographic bars punching each concept word on beat.", ["words", "punch", "concept", "list"]),
        ("mc-liquid-shape", "Motion-Copy: Liquid Elastic Morph", "8-segment liquid puddle morphing organically into card/pill shapes with elastic settle.", ["liquid", "water", "fluid", "morph"]),
        ("mc-scramble-title", "Motion-Copy: Deterministic Cipher Scramble", "Frame-deterministic cipher glyph scramble resolving onto crisp Arabic title.", ["tech", "mystery", "secret", "code"]),
        ("mc-end-card", "Motion-Copy: Motion-Copy End Card", "Clean handle/CTA lockup closing the narrative loop.", ["cta", "outro", "follow"]),
        ("mc-manifesto-reel", "Motion-Copy: Multi-Beat Manifesto Sequence", "Full sequence cycling bullet statements smoothly across long segments.", ["manifesto", "rules", "list"]),
    ]
    for sid, title, desc, tags in mc_recipes:
        snippets.append({
            "id": sid,
            "library": "motion_copy",
            "render_mode": "procedural_scene",
            "engine": "motion_copy",
            "title": title,
            "category": "motion-copy-recipes",
            "tags": ["motion-copy", "gsap", *tags],
            "description": desc,
            "visual_role": desc,
            "best_uses": ["High-craft kinetic typographic/pathway beat rendered as transparent VP9 alpha WebM"],
            "sequence": "Render via render_procedural_scene (engine='motion_copy', preset_or_template='<preset>') -> adds work/overlays/<scene>.webm into hyperframes[].",
            "composability": ["paper-3d-motion", "flow-cinematic"],
            "constraints": ["Supports bgColor='#EADBC0' / accentColor='#8B3A2B' / inkColor='#1F1812' or transparent=true."],
            "defaultProps": {"title": "", "subtitle": "", "transparent": True},
            "modifiable_props": ["title", "subtitle", "kicker", "items", "metric", "progress", "transparent", "bgColor", "accentColor"],
        })

    for eff, desc in [
        ("vfx-rgb-glitch", "Real-time @vfx-js WebGL RGB chromatic split shader card for shocking facts."),
        ("vfx-holo-pixel", "Real-time @vfx-js WebGL holographic pixel dissolve shader banner."),
        ("vfx-crt-retro", "Real-time @vfx-js WebGL CRT phosphor scanline distortion badge."),
    ]:
        snippets.append({
            "id": eff,
            "library": "vfx_webgl",
            "render_mode": "procedural_scene",
            "engine": "vfx_webgl",
            "title": f"VFX Shader: {_humanize(eff[4:])}",
            "category": "webgl-shaders",
            "tags": ["vfx", "webgl", "shader", eff[4:]],
            "description": desc,
            "visual_role": desc,
            "best_uses": ["Shocking hook or glitch transition overlay"],
            "sequence": "Render via render_procedural_scene (engine='vfx_webgl') -> adds transparent .webm into hyperframes[].",
            "composability": ["flow-cinematic", "paper-3d-motion"],
            "constraints": ["Keep under 4.5s for punchy impact."],
            "defaultProps": {"title": "", "kicker": "", "style": "unboxed"},
            "modifiable_props": ["title", "kicker", "subtitle", "icon", "style", "placement"],
        })

    # 5. 16 Viedit Core motionOverlays[]
    core_overlays = [
        ("core-editorial-cover", "Editorial", "Newspaper/magazine masthead cover with animated rules on parchment or dark theme.", ["kicker", "metric", "title", "subtitle"]),
        ("core-chapter-title", "Editorial", "Section divider with kicker badge and expanding ink hairline.", ["kicker", "title", "subtitle"]),
        ("core-quote-highlight", "Editorial", "Quote card with animated highlighter marker wipe over `highlightText`.", ["title", "highlightText", "subtitle"]),
        ("core-lower-third", "Editorial", "Accent-bordered source or speaker lower-third bar.", ["title", "subtitle"]),
        ("core-subscribe-cta", "CTA", "Spring-animated pulsing call-to-action pill.", ["title", "subtitle"]),
        ("core-stat-counter", "Data Viz", "easeOutExpo numeric counter with circular SVG ring.", ["kicker", "title", "subtitle", "values", "metric"]),
        ("core-donut-chart", "Data Viz", "Animated SVG ring percentage chart.", ["kicker", "title", "values", "metric"]),
        ("core-bar-chart", "Data Viz", "Staggered vertical bar chart comparing multiple values.", ["kicker", "title", "items", "values", "metric"]),
        ("core-comparison-chart", "Data Viz", "Side-by-side 2-card comparison with animated ratio bars.", ["kicker", "title", "items", "values", "metric"]),
        ("core-funnel-chart", "Data Viz", "Stepped funnel stages showing drop-off proportions.", ["kicker", "title", "items", "values", "metric"]),
        ("core-bullet-chart", "Data Viz", "Target-benchmark horizontal bullet chart.", ["kicker", "title", "items", "values", "metric"]),
        ("core-progress-steps", "Sequence", "Numbered sequential cards sliding in step-by-step.", ["kicker", "title", "items"]),
        ("core-timeline-era", "Sequence", "Vertical milestone timeline with growing track ('Year | Event').", ["kicker", "title", "items"]),
        ("core-explainer-flow", "Sequence", "Cause-and-effect node flow diagram with directional arrows.", ["kicker", "title", "items"]),
        ("core-grid-bg", "Backdrop", "Warm aged parchment `#EADBC0` grid backdrop layer (or dark grid).", ["theme", "title"]),
        ("core-bokeh-bg", "Backdrop", "Deterministic seeded floating bokeh particles backdrop.", ["theme"]),
    ]
    for sid, subcat, desc, mprops in core_overlays:
        tname = sid[5:]
        snippets.append({
            "id": sid,
            "library": "viedit_core",
            "render_mode": "motion_overlay",
            "title": f"Core: {_humanize(tname)}",
            "category": "viedit-core-" + subcat.lower().replace(" ", "-"),
            "tags": ["core", tname, *tname.split("-"), subcat.lower()],
            "description": desc,
            "visual_role": desc,
            "best_uses": [f"Lightweight inline Arabic {subcat} overlay placed directly in motionOverlays[]"],
            "sequence": f"Place directly in motionOverlays[] with template='{tname}', theme='editorial'|'dark'.",
            "composability": ["remotion_families", "rve_templates"],
            "constraints": ["Prefer remotion_families/rve_templates/stickman_studio alongside core-grid-bg for rich illustrated scenes."],
            "defaultProps": {"template": tname, "theme": "editorial", "rtl": True},
            "modifiable_props": mprops,
        })

    # Summarize categories & libraries
    categories = {}
    libraries = {}
    for s in snippets:
        lib = s["library"]
        libraries[lib] = libraries.get(lib, 0) + 1
        cat = s["category"]
        if cat not in categories:
            categories[cat] = {
                "category": cat,
                "library": lib,
                "count": 0,
                "role": s["visual_role"],
                "sample_ids": [],
            }
        categories[cat]["count"] += 1
        if len(categories[cat]["sample_ids"]) < 4:
            categories[cat]["sample_ids"].append(s["id"])

    payload = {
        "version": "2.0",
        "total_snippets": len(snippets),
        "libraries": libraries,
        "categories": sorted(categories.values(), key=lambda x: (-x["count"], x["category"])),
        "stickman_meta": {
            "poses": stk["poses"],
            "style_packs": stk["style_packs"],
        },
        "snippets": snippets,
    }
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"Wrote {len(snippets)} snippets across {len(categories)} categories to {OUT_PATH}")
    print("Library breakdown:", libraries)


if __name__ == "__main__":
    build_catalog()
