"""Bulk Google Flow prompt preparation and downloaded-filename auto-sorter.

Standalone module following reels-studio-kit conventions (not yet wired into
server.py / reels_routes.py / reels_mcp.py).

Why this exists
---------------
When generating up to 24 images concurrently in Google Flow and choosing
"Select All -> Download", Flow names each JPEG using words taken from the
prompt, and finishes out of order. Standard Flow JSON prompts begin with
identical keys (``task``, ``aspect_ratio``, ``coordinate_system``, ``style``),
which causes downloaded filenames to collide on boilerplate words.

This module provides two complementary halves:
1. ``prepare_bulk_prompts``: chunks a prompt list into batches of up to 24,
   computes IDF-distinctive ``filename_hint`` slugs per beat, moves
   ``scene_id`` / ``filename_hint`` / ``subject_anchor`` to the top of each
   JSON object (keeping ``elements[]`` back-to-front per ``flow_json_prompt``
   Rule 7), and validates each transformed prompt with ``flow_json_prompt``.
2. ``match_bulk_downloads``: maps out-of-order downloaded image filenames back
   to their planned beats via:
     - Tier 1 (``T1_EXACT_ID``): exact ``scene_id`` / ``B01`` / ``S01`` match
     - Tier 2 (``T2_UNIQUE_KW``): IDF-weighted subject-keyword overlap (ignoring
       shared style boilerplate)
     - Pass 2 (``T2_ELIMINATED``): 1-to-1 elimination across unclaimed beats
       after high-confidence matches are locked
     - Tier 3 (``T3_AMBIGUOUS``): flags unresolved/colliding files instead of
       silently mis-sorting them
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import flow_json_prompt as _fj

DEFAULT_BATCH_SIZE = 24
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
DEFAULT_FLOW_IMAGES_URL = "https://flow.google.com/project/bb76c748-12e9-4ab6-9ee6-34e63f514357"
_FLOW_PROJECT_ID_RE = re.compile(r"/project/([^/?#]+)", re.IGNORECASE)


def _match_flow_tab_url(page_url: str, target: str) -> bool:
    """Match a Flow browser tab by canonical project ID when target has /project/<id>, else substring."""
    url = str(page_url or "").strip()
    want = str(target or "").strip()
    if not url or not want:
        return False
    m_want = _FLOW_PROJECT_ID_RE.search(want)
    if m_want:
        m_url = _FLOW_PROJECT_ID_RE.search(url)
        return bool(m_url and m_url.group(1).lower() == m_want.group(1).lower())
    return want.lower() in url.lower()

# Generic English / collage / photography filler words that should never anchor
# a scene slug or inflate keyword match scores.
STOPWORDS = frozenset({
    "a", "an", "the", "of", "in", "on", "at", "by", "to", "for", "with", "and", "or",
    "its", "it", "is", "are", "from", "over", "into", "around", "across", "along",
    "above", "below", "beside", "against", "through", "toward", "under", "up", "down",
    "top", "bottom", "left", "right", "center", "centre", "middle", "single", "one",
    "two", "three", "tiny", "small", "large", "clean", "clear", "flat", "dark",
    "rough", "hand", "drawn", "cut", "torn", "black", "white", "red", "yellow",
    "mustard", "tan", "gray", "grey", "ink", "hot", "subtle", "faded", "aged",
    "vintage", "archival", "halftone", "cutout", "cutouts", "collage", "photo",
    "photograph", "image", "picture", "paper", "newsprint", "edges", "edge",
    "border", "borders", "offset", "stroke", "strokes", "corner", "strip", "strips",
    "masking", "tape", "fragment", "fragments", "scrap", "scraps", "pin", "pins",
    "brass", "string", "showing", "shown", "featuring", "representing", "marking",
    "highlighted", "framed", "pinned", "taped", "layered", "minimal", "editorial",
    "documentary", "style", "tone", "surface", "surfaces", "jpg", "jpeg", "png",
    "webp", "flow", "gen", "generated", "scene", "beat",
})

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_EXT_RE = re.compile(r"\.(jpe?g|png|webp)$", re.IGNORECASE)
_ID_RE = re.compile(r"(?:^|[^a-z0-9])([bs]\d{2,3})(?:[^a-z0-9]|$)", re.IGNORECASE)
_TRUNC_PREFIX_RE = re.compile(r"([a-z0-9]{3,})(?:…|\.{3})", re.IGNORECASE)
_ALT_SCENE_ID_RE = re.compile(r'"scene_id"\s*:\s*"([^"]+)"', re.IGNORECASE)
_ALT_HINT_RE = re.compile(r'"filename_hint"\s*:\s*"([^"]+)"', re.IGNORECASE)
_NO_RENDERED_ID_CLAUSE = "scene id or filename hint rendered in image"


def tokenize(text: str) -> List[str]:
    """Lowercase alphanumeric tokens (>= 2 chars), excluding boilerplate stopwords."""
    if not text:
        return []
    return [t for t in _NON_ALNUM_RE.split(text.lower()) if len(t) >= 2 and t not in STOPWORDS]


def _extract_subject_description(prompt: Dict[str, Any]) -> str:
    """Return the primary subject description from Schema B or Schema A prompts."""
    if prompt.get("subject_anchor"):
        return str(prompt["subject_anchor"]).strip()

    elements = prompt.get("elements")
    if isinstance(elements, list):
        for el in elements:
            if isinstance(el, dict) and str(el.get("id", "")).lower() == "subject":
                return str(el.get("description", "")).strip()
        for el in elements:
            if isinstance(el, dict) and el.get("description") and str(el.get("id", "")).lower() != "background":
                return str(el.get("description", "")).strip()

    scene_subjects = prompt.get("scene_and_subjects")
    if isinstance(scene_subjects, str):
        return scene_subjects.strip()
    if isinstance(scene_subjects, dict):
        return json.dumps(scene_subjects, ensure_ascii=False)
    return ""


def _scene_id_for(prompt: Dict[str, Any], fallback_index: int) -> str:
    """Derive a stable uppercase scene ID such as ``B01`` or ``S01``."""
    raw = prompt.get("scene_id")
    if isinstance(raw, str) and raw.strip():
        return raw.strip().upper()
    beat_num = prompt.get("beat_number")
    if isinstance(beat_num, int) and beat_num > 0:
        return f"B{beat_num:02d}"
    return f"B{fallback_index:02d}"


def build_unique_slugs(
    prompts: Sequence[Dict[str, Any]],
    *,
    max_words: int = 4,
) -> Dict[str, str]:
    """Build an IDF-distinctive ``filename_hint`` slug for each prompt."""
    per_id_tokens: Dict[str, List[str]] = {}
    doc_freq: Counter[str] = Counter()

    for idx, p in enumerate(prompts, start=1):
        sid = _scene_id_for(p, idx)
        toks = tokenize(_extract_subject_description(p))
        per_id_tokens[sid] = toks
        for tok in set(toks):
            doc_freq[tok] += 1

    slugs: Dict[str, str] = {}
    for sid, toks in per_id_tokens.items():
        deduped: List[str] = []
        seen = set()
        for t in toks:
            if t not in seen:
                seen.add(t)
                deduped.append(t)
        # Prefer words appearing in fewer beats, then earlier narrative position.
        ranked = sorted(deduped, key=lambda t: (doc_freq[t], toks.index(t)))
        chosen = ranked[:max_words]
        slugs[sid] = f"{sid}_" + "_".join(chosen) if chosen else sid
    return slugs


def reorder_prompt_unique_lead(
    prompt: Dict[str, Any],
    *,
    scene_id: str,
    filename_hint: str,
) -> Dict[str, Any]:
    """Place unique identity fields first and shared boilerplate last.

    Keeps ``elements[]`` in back-to-front order (per ``flow_json_prompt`` Rule 7).
    """
    subject_anchor = _extract_subject_description(prompt)
    out: Dict[str, Any] = {
        "scene_id": scene_id,
        "filename_hint": filename_hint,
        "subject_anchor": subject_anchor,
    }

    # Copy all other keys, pushing boilerplate style/negative fields to the end.
    trailing_keys = ("task", "aspect_ratio", "coordinate_system", "style", "negative_prompt")
    for k, v in prompt.items():
        if k in out or k in trailing_keys:
            continue
        out[k] = v

    for k in trailing_keys:
        if k not in prompt:
            continue
        if k == "negative_prompt" and isinstance(prompt[k], list):
            neg = list(prompt[k])
            if _NO_RENDERED_ID_CLAUSE not in [str(x).lower() for x in neg]:
                neg.append(_NO_RENDERED_ID_CLAUSE)
            out[k] = neg
        else:
            out[k] = prompt[k]

    if "negative_prompt" not in out:
        out["negative_prompt"] = [_NO_RENDERED_ID_CLAUSE]
    return out


def chunk_batches(items: Sequence[Any], batch_size: int = DEFAULT_BATCH_SIZE) -> List[List[Any]]:
    """Split ``items`` into chunks of at most ``batch_size``."""
    size = max(1, int(batch_size))
    return [list(items[i : i + size]) for i in range(0, len(items), size)]


def prepare_bulk_prompts(
    prompts: Sequence[Dict[str, Any]],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    max_slug_words: int = 4,
) -> Dict[str, Any]:
    """Transform, validate, and batch prompts for Google Flow bulk generation."""
    if not isinstance(prompts, Sequence) or isinstance(prompts, (str, bytes)):
        raise ValueError("prompts must be a sequence of JSON prompt dicts")

    slugs = build_unique_slugs(prompts, max_words=max_slug_words)
    transformed: List[Dict[str, Any]] = []
    manifest: List[Dict[str, Any]] = []
    invalid: List[Dict[str, Any]] = []

    for idx, p in enumerate(prompts, start=1):
        sid = _scene_id_for(p, idx)
        hint = slugs[sid]
        new_p = reorder_prompt_unique_lead(p, scene_id=sid, filename_hint=hint)
        validation = _fj.validate_flow_json_prompt(new_p)
        if not validation.get("valid", False):
            invalid.append({"scene_id": sid, "reason_codes": validation.get("reason_codes", [])})

        transformed.append(new_p)
        manifest.append({
            "index": idx,
            "scene_id": sid,
            "beat_number": p.get("beat_number", idx),
            "timecode": p.get("timecode"),
            "target_filename": f"scene{idx:02d}.jpg",
            "filename_hint": hint,
            "subject_anchor": new_p["subject_anchor"],
            "style_text": json.dumps(p.get("style", {}), ensure_ascii=False) if isinstance(p.get("style"), (dict, list)) else str(p.get("style", "")),
            "valid_flow_json": bool(validation.get("valid", False)),
        })

    batches = chunk_batches(transformed, batch_size=batch_size)
    return {
        "total": len(transformed),
        "batch_size": batch_size,
        "batch_count": len(batches),
        "batches": batches,
        "prompts": transformed,
        "manifest": manifest,
        "invalid": invalid,
    }


def _build_scoring_index(manifest: Sequence[Dict[str, Any]]) -> Tuple[Dict[str, set], Counter[str], set]:
    """Compute per-scene token sets, document frequencies, and shared style noise."""
    scene_tokens: Dict[str, set] = {}
    doc_freq: Counter[str] = Counter()
    all_subject_tokens: set = set()
    style_noise: set = set()

    for entry in manifest:
        sid = str(entry["scene_id"]).upper()
        toks = set(tokenize(f"{entry.get('subject_anchor', '')} {entry.get('filename_hint', '')}"))
        scene_tokens[sid] = toks
        all_subject_tokens.update(toks)
        for t in toks:
            doc_freq[t] += 1
        style_noise.update(tokenize(str(entry.get("style_text", ""))))

    # Never filter out tokens that legitimately identify a scene subject.
    style_noise -= all_subject_tokens
    return scene_tokens, doc_freq, style_noise


def match_bulk_downloads(
    filenames: Sequence[str],
    manifest: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Match out-of-order downloaded image filenames back to planned manifest entries."""
    by_id: Dict[str, Dict[str, Any]] = {str(e["scene_id"]).upper(): e for e in manifest}
    scene_tokens, doc_freq, style_noise = _build_scoring_index(manifest)
    n_scenes = max(1, len(manifest))

    results: List[Dict[str, Any]] = []
    locked_ids: set = set()
    pending_indices: List[int] = []
    scored_candidates: Dict[int, List[Tuple[float, str, List[str]]]] = {}

    # Pass 1: Tier 1 exact ID match + high-confidence Tier 2 unique keyword match.
    for i, fname in enumerate(filenames):
        stem = _EXT_RE.sub("", Path(fname).name)

        id_match = _ID_RE.search(stem)
        if id_match:
            cand_id = id_match.group(1).upper()
            if cand_id in by_id and cand_id not in locked_ids:
                locked_ids.add(cand_id)
                results.append({
                    "file": fname,
                    "scene_id": cand_id,
                    "beat_number": by_id[cand_id].get("beat_number"),
                    "target_filename": by_id[cand_id].get("target_filename"),
                    "tier": "T1_EXACT_ID",
                    "score": 1.0,
                    "confidence": "high",
                    "hits": [cand_id.lower()],
                })
                continue

        ftoks = [t for t in tokenize(stem) if t not in style_noise]
        fset = set(ftoks)
        trunc_prefixes = [
            m.group(1).lower()
            for m in _TRUNC_PREFIX_RE.finditer(stem)
        ]
        # Avoid double-counting a truncated prefix as an exact token.
        exact_set = fset - set(trunc_prefixes)
        scores: List[Tuple[float, str, List[str]]] = []
        for sid, stokens in scene_tokens.items():
            hits = sorted(t for t in exact_set if t in stokens)
            score = sum((n_scenes / doc_freq[t]) for t in hits)
            for pref in trunc_prefixes:
                pref_matches = sorted(t for t in stokens if t.startswith(pref) and t not in hits)
                if pref_matches:
                    best_tok = min(pref_matches, key=lambda t: doc_freq[t])
                    # Slightly discounted compared to full-word match.
                    score += (n_scenes / doc_freq[best_tok]) * 0.75
                    hits.append(f"{pref}->{best_tok}")
            scores.append((round(score, 2), sid, hits))
        scores.sort(key=lambda item: (-item[0], item[1]))
        scored_candidates[i] = scores

        best_score, best_id, best_hits = scores[0]
        second_score = scores[1][0] if len(scores) > 1 else 0.0
        gap = round(best_score - second_score, 2)

        if best_score >= n_scenes and gap >= (n_scenes * 0.5) and best_id not in locked_ids:
            locked_ids.add(best_id)
            results.append({
                "file": fname,
                "scene_id": best_id,
                "beat_number": by_id[best_id].get("beat_number"),
                "target_filename": by_id[best_id].get("target_filename"),
                "tier": "T2_UNIQUE_KW",
                "score": best_score,
                "confidence": "high",
                "hits": best_hits,
            })
        else:
            pending_indices.append(i)
            results.append({
                "file": fname,
                "scene_id": None,
                "beat_number": None,
                "target_filename": None,
                "tier": "T3_AMBIGUOUS",
                "score": best_score,
                "confidence": "needs_review",
                "hits": best_hits,
                "candidates": [
                    {"scene_id": sid, "score": sc, "hits": hits}
                    for sc, sid, hits in scores[:3]
                    if sc > 0
                ],
            })

    # Pass 2: 1-to-1 elimination across remaining unclaimed scenes.
    progress = True
    while progress and pending_indices:
        progress = False
        next_pending: List[int] = []
        for i in pending_indices:
            rem_scores = [
                item for item in scored_candidates.get(i, [])
                if item[1] not in locked_ids and item[0] > 0
            ]
            if not rem_scores:
                next_pending.append(i)
                continue
            best_score, best_id, best_hits = rem_scores[0]
            second_score = rem_scores[1][0] if len(rem_scores) > 1 else 0.0
            if len(rem_scores) == 1 or best_score > second_score:
                locked_ids.add(best_id)
                results[i] = {
                    "file": filenames[i],
                    "scene_id": best_id,
                    "beat_number": by_id[best_id].get("beat_number"),
                    "target_filename": by_id[best_id].get("target_filename"),
                    "tier": "T2_ELIMINATED",
                    "score": best_score,
                    "confidence": "medium",
                    "hits": best_hits,
                }
                progress = True
            else:
                next_pending.append(i)
        pending_indices = next_pending

    matched_count = sum(1 for r in results if r["scene_id"] is not None)
    flagged_count = len(results) - matched_count
    unclaimed = [sid for sid in by_id if sid not in locked_ids]

    return {
        "total_files": len(filenames),
        "total_scenes": len(manifest),
        "matched": matched_count,
        "flagged": flagged_count,
        "unclaimed_scenes": unclaimed,
        "results": results,
    }


def apply_matches(
    match_report: Dict[str, Any],
    downloads_dir: Path,
    out_dir: Path,
    *,
    dry_run: bool = True,
    force: bool = False,
) -> List[Dict[str, str]]:
    """Copy matched files into ``out_dir`` as ``scene01.jpg``..``sceneNN.jpg``."""
    actions: List[Dict[str, str]] = []
    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)

    for r in match_report.get("results", []):
        if not r.get("scene_id") or not r.get("target_filename"):
            actions.append({"src": str(r["file"]), "dst": "", "status": "skipped_ambiguous"})
            continue
        src = downloads_dir / r["file"]
        ext = src.suffix.lower() or ".jpg"
        dst_name = Path(r["target_filename"]).with_suffix(ext).name
        dst = out_dir / dst_name
        if dst.exists() and not force:
            actions.append({"src": str(src), "dst": str(dst), "status": "skipped_exists"})
            continue
        if not dry_run:
            shutil.copy2(src, dst)
        actions.append({"src": str(src), "dst": str(dst), "status": "dry_run" if dry_run else "copied"})
    return actions


def extract_scene_meta_from_alt(alt_text: str) -> Tuple[Optional[str], Optional[str]]:
    """Extract ``(scene_id, filename_hint)`` from a Flow tile's ``alt`` prompt snippet."""
    if not alt_text:
        return None, None
    sid_m = _ALT_SCENE_ID_RE.search(alt_text)
    hint_m = _ALT_HINT_RE.search(alt_text)
    sid = sid_m.group(1).strip().upper() if sid_m else None
    hint = re.sub(r"[^a-zA-Z0-9_-]+", "_", hint_m.group(1).strip()).strip("_") if hint_m else None
    if not sid:
        id_m = _ID_RE.search(alt_text)
        if id_m:
            sid = id_m.group(1).upper()
    return sid, hint


async def download_flow_tiles_in_sequence(
    out_dir: Path,
    *,
    cdp_url: str = "http://127.0.0.1:9223",
    url_contains: Optional[str] = None,
    manifest: Optional[Sequence[Dict[str, Any]]] = None,
    name_mode: str = "hint",
    timeout_ms: int = 20000,
) -> Dict[str, Any]:
    """Download already-generated Flow tiles in exact sequence using DOM ``alt`` metadata.

    Because Google Flow strips ``scene_id`` from its AI-generated download
    filenames but preserves the leading prompt text on each tile's ``<img>``
    ``alt`` attribute, pairing each tile's ``Download`` button with its
    ``alt`` gives 100% deterministic filenames with zero guessing.
    """
    from playwright.async_api import async_playwright

    target_url = (
        str(url_contains).strip()
        if url_contains is not None and str(url_contains).strip()
        else (os.environ.get("REELS_FLOW_IMAGES_URL") or "").strip() or DEFAULT_FLOW_IMAGES_URL
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    by_id = {str(e["scene_id"]).upper(): e for e in (manifest or [])}

    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(cdp_url)
        page = None
        for ctx in browser.contexts:
            for pg in ctx.pages:
                if _match_flow_tab_url(pg.url, target_url):
                    page = pg
                    break
            if page:
                break
        if page is None:
            await browser.close()
            raise RuntimeError(f"No open tab matching {target_url!r} at {cdp_url}")

        # Build a src -> longest alt map (Flow renders each image in both the grid
        # and the chat panel; the chat panel copy carries the leading JSON prompt).
        tile_meta = await page.evaluate("""() => {
            const altBySrc = {};
            for (const img of document.querySelectorAll('img')) {
                const s = img.currentSrc || img.src || '';
                if (!s.includes('flow.google.com/asb/')) continue;
                const alt = img.alt || '';
                if (!altBySrc[s] || alt.length > altBySrc[s].length) {
                    altBySrc[s] = alt;
                }
            }
            const btns = Array.from(document.querySelectorAll('button[aria-label="Download"]'));
            return btns.map((btn, idx) => {
                // Walk up to the nearest container holding the tile's <img>
                let node = btn.parentElement;
                let src = '';
                let localAlt = '';
                for (let depth = 0; depth < 8 && node; depth++) {
                    const img = node.querySelector('img[src*="flow.google.com/asb/"]');
                    if (img) {
                        src = img.currentSrc || img.src || '';
                        localAlt = img.alt || '';
                        break;
                    }
                    node = node.parentElement;
                }
                const bestAlt = (altBySrc[src] && altBySrc[src].length >= localAlt.length)
                    ? altBySrc[src]
                    : localAlt;
                return { btn_index: idx, src, alt: bestAlt };
            });
        }""")

        saved: List[Dict[str, Any]] = []
        for entry in tile_meta:
            idx = entry["btn_index"]
            alt = entry.get("alt") or ""
            sid, hint = extract_scene_meta_from_alt(alt)

            async with page.expect_download(timeout=timeout_ms) as dl_info:
                await page.evaluate(f"""() => {{
                    const btns = document.querySelectorAll('button[aria-label="Download"]');
                    if (btns[{idx}]) btns[{idx}].click();
                }}""")
            dl = await dl_info.value
            flow_name = dl.suggested_filename
            ext = Path(flow_name).suffix.lower() or ".jpg"

            tier = "T0_DOM_ALT"
            if not sid and manifest:
                mrep = match_bulk_downloads([flow_name], manifest)
                hit = mrep["results"][0] if mrep["results"] else {}
                sid = hit.get("scene_id")
                tier = hit.get("tier") or "T3_AMBIGUOUS"

            target_base = None
            if sid and name_mode == "scene" and sid in by_id:
                target_base = Path(str(by_id[sid]["target_filename"])).stem
            elif sid and name_mode == "hint":
                target_base = hint or (by_id[sid].get("filename_hint") if sid in by_id else None) or sid
            elif sid and name_mode == "id":
                target_base = sid
            elif sid and name_mode == "both":
                scene_stem = Path(str(by_id[sid]["target_filename"])).stem if sid in by_id else sid
                target_base = f"{scene_stem}_{hint or sid}"
            else:
                target_base = Path(flow_name).stem

            dest = out_dir / f"{target_base}{ext}"
            await dl.save_as(str(dest))
            saved.append({
                "tile_index": idx,
                "scene_id": sid,
                "filename_hint": hint,
                "flow_filename": flow_name,
                "saved_as": dest.name,
                "size_bytes": dest.stat().st_size,
                "tier": tier,
            })

        await browser.close()

    # Return sorted strictly by scene_id when available
    saved_sorted = sorted(saved, key=lambda r: (r["scene_id"] is None, r["scene_id"] or "", r["tile_index"]))
    return {
        "total_tiles": len(tile_meta),
        "downloaded": len(saved_sorted),
        "out_dir": str(out_dir),
        "files": saved_sorted,
    }


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Prepare bulk Flow prompts and auto-sort downloaded JPEGs.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_prep = sub.add_parser("prepare", help="Rewrite prompts with unique leading anchors and split into <=24 batches.")
    p_prep.add_argument("--input", required=True, help="JSON array of Flow prompts.")
    p_prep.add_argument("--out-dir", required=True, help="Directory for batch_*.json and manifest.json.")
    p_prep.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)

    p_match = sub.add_parser("match", help="Match downloaded image files against manifest.json.")
    p_match.add_argument("--manifest", required=True, help="Path to manifest.json created by prepare.")
    p_match.add_argument("--downloads", required=True, help="Directory containing Flow-downloaded images.")
    p_match.add_argument("--out-dir", default="", help="Destination directory for sorted sceneXX.jpg files.")
    p_match.add_argument("--apply", action="store_true", help="Copy files into --out-dir (default: dry run).")
    p_match.add_argument("--force", action="store_true", help="Overwrite existing destination files.")

    p_dl = sub.add_parser("download-cdp", help="Download already-generated Flow tiles in sequence via Chrome CDP alt metadata.")
    p_dl.add_argument("--out-dir", required=True, help="Destination directory for renamed JPEGs.")
    p_dl.add_argument("--cdp-url", default="http://127.0.0.1:9223")
    p_dl.add_argument("--url", dest="url_contains", default="", help="Flow Images project URL or substring (defaults to REELS_FLOW_IMAGES_URL).")
    p_dl.add_argument("--manifest", default="", help="Optional manifest.json from prepare.")
    p_dl.add_argument("--name-mode", choices=("hint", "scene", "id", "both"), default="hint")

    args = parser.parse_args()
    if args.cmd == "download-cdp":
        import asyncio
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8")) if args.manifest else None
        result = asyncio.run(download_flow_tiles_in_sequence(
            Path(args.out_dir),
            cdp_url=args.cdp_url,
            url_contains=args.url_contains or None,
            manifest=manifest,
            name_mode=args.name_mode,
        ))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "prepare":
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        bundle = prepare_bulk_prompts(raw, batch_size=args.batch_size)
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "manifest.json").write_text(
            json.dumps(bundle["manifest"], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        for idx, batch in enumerate(bundle["batches"], start=1):
            (out_dir / f"batch_{idx:02d}.json").write_text(
                json.dumps(batch, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        print(json.dumps({
            "total": bundle["total"],
            "batch_count": bundle["batch_count"],
            "invalid_count": len(bundle["invalid"]),
            "out_dir": str(out_dir),
        }, indent=2))
        return 0 if not bundle["invalid"] else 1

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    downloads_dir = Path(args.downloads)
    files = sorted(
        p.name for p in downloads_dir.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
    )
    report = match_bulk_downloads(files, manifest)
    if args.out_dir:
        report["actions"] = apply_matches(
            report,
            downloads_dir,
            Path(args.out_dir),
            dry_run=not args.apply,
            force=args.force,
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["flagged"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(_cli())
