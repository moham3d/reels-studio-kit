"""Publisher-Only platform orchestrator.

Policies:
  - YouTube: API only (upload, reschedule, delete, comments, stats).
  - Facebook: Graph API v21.0 with automatic Chrome CDP (:9223) fallback.
  - Instagram: Graph API v21.0 with automatic Chrome CDP (:9223) fallback.
    * When scheduled: video is held temporarily at ``.ig_scheduled.mp4`` ONLY
      until its publish time arrives, then published and deleted immediately.
  - TikTok: Chrome CDP (:9223) only.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import channels
import job_queue
import meta_upload
import publish_all
import reel_store
import youtube_upload

logger = logging.getLogger("reels.platform_ops")


def _build_caption(meta: Dict[str, Any]) -> str:
    title = str(meta.get("title") or "").strip()
    desc = str(meta.get("description") or "").strip()
    tags_raw = meta.get("hashtags") or []
    tags = " ".join(tags_raw) if isinstance(tags_raw, list) else str(tags_raw).strip()
    parts = [p for p in (title, desc, tags) if p]
    return "\n\n".join(parts)[:2200]


def _yt_meta_from_reel(meta: Dict[str, Any]) -> Dict[str, Any]:
    tags_raw = meta.get("hashtags") or []
    tags = [str(t).lstrip("#").strip() for t in (tags_raw if isinstance(tags_raw, list) else str(tags_raw).split()) if str(t).strip()]
    return {
        "title": str(meta.get("title") or meta.get("reel_id") or "")[:100],
        "description": _build_caption(meta),
        "tags": tags[:15],
        "privacyStatus": "public",
    }


def _compute_status(meta: Dict[str, Any], errors: Dict[str, str], target_platforms: List[str]) -> str:
    has_any = reel_store.has_any_platform_url(meta)
    pending_ig = bool(meta.get("pending_ig_video"))
    if pending_ig and not errors:
        return "scheduled" if not has_any else "partial"
    if errors and has_any:
        return "partial"
    if errors and not has_any:
        return "failed"
    if meta.get("scheduled_at") and target_platforms:
        return "scheduled"
    if has_any:
        return "published"
    return "pending"


async def _cdp_delete_url(url: str, platform: str) -> Dict[str, Any]:
    """Best-effort browser CDP delete fallback for Facebook / Instagram / TikTok."""
    from playwright.async_api import async_playwright

    ws_url = publish_all._cdp_ws_url()
    async with async_playwright() as p:
        b = await p.chromium.connect_over_cdp(ws_url, timeout=30000)
        ctx = b.contexts[0]
        pg = await ctx.new_page()
        try:
            await pg.goto(url, wait_until="domcontentloaded", timeout=30000)
            await publish_all._check_cdp_auth(pg, platform)
            await pg.wait_for_timeout(1500)
            # Open more/options menu and attempt Delete
            menu_btn = pg.locator(
                '[aria-label*="More" i], [aria-label*="Actions" i], [aria-label*="Options" i], [aria-label*="المزيد"]'
            ).first
            await menu_btn.click(timeout=10000)
            await pg.wait_for_timeout(800)
            del_btn = pg.locator('text=/^(Delete|Remove|حذف)/i').first
            await del_btn.click(timeout=10000)
            await pg.wait_for_timeout(800)
            confirm_btn = pg.locator('button:has-text("Delete"), [role="button"]:has-text("Delete"), button:has-text("حذف")').last
            await confirm_btn.click(timeout=10000)
            await pg.wait_for_timeout(1500)
            return {"via": "cdp", "deleted": True, "url": url}
        finally:
            try:
                await pg.close()
            except Exception:
                pass


def publish_reel_video(
    reel_id: str,
    video_path: str,
    platforms: List[str],
    *,
    scheduled_at: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Upload a video directly to requested platforms and clean up temp storage.

    If ``instagram`` is requested AND ``scheduled_at`` is provided:
      - All other platforms are uploaded immediately with native scheduling.
      - Instagram video is saved temporarily to ``.ig_scheduled.mp4`` and
        published automatically when ``scheduled_at`` arrives, then deleted.
    """
    meta = reel_store.read_reel(reel_id)
    cid = meta["channel_id"]
    fmt = meta.get("format") or "reel"
    ch = channels.get_channel(cid)
    enabled_map = ch.get("enabled_platforms") or {}

    norm_platforms = publish_all.normalize_platforms(platforms, fmt=fmt)
    caption = _build_caption(meta)
    cover_name = meta.get("cover_file") or reel_store.find_cover(reel_id)
    cover_path = os.path.join(reel_store.reel_dir(reel_id), cover_name) if cover_name else None

    dt_utc = None
    rfc3339_utc = None
    sched_ts = None
    if scheduled_at:
        dt_utc, rfc3339_utc, sched_ts = publish_all.parse_scheduled_at(scheduled_at, require_future=True)
        meta["scheduled_at"] = rfc3339_utc

    results: Dict[str, Any] = dict(meta.get("publish_results") or {})
    errors: Dict[str, str] = {}

    for plat in norm_platforms:
        url_key = reel_store.PLATFORM_URL_KEYS[plat]
        if not force and meta.get(url_key):
            results[plat] = {"skipped": True, "reason": "already_published", "url": meta[url_key]}
            continue

        if not enabled_map.get(plat, False):
            msg = f"Platform '{plat}' is disabled for channel '{cid}'."
            errors[plat] = msg
            results[plat] = {"error": msg}
            continue

        try:
            if plat == "youtube":
                # YouTube: API ONLY
                yt_meta = _yt_meta_from_reel(meta)
                yt_res = youtube_upload.upload_video(
                    video_path,
                    yt_meta,
                    thumbnail=cover_path,
                    publish_at=rfc3339_utc,
                    channel_id=cid,
                )
                url = str(yt_res.get("url") or "").strip()
                if url:
                    meta["youtube_url"] = url
                results["youtube"] = {**yt_res, "via": "api", "scheduled_at": rfc3339_utc}

            elif plat == "facebook":
                # Facebook: Graph API with automatic Chrome CDP fallback
                try:
                    if fmt == "long":
                        fb_res = meta_upload.upload_facebook_video(
                            video_path,
                            meta.get("title") or reel_id,
                            caption,
                            scheduled_ts=sched_ts,
                            channel_id=cid,
                        )
                    else:
                        fb_res = meta_upload.upload_facebook_reel(
                            video_path,
                            caption,
                            scheduled_ts=sched_ts,
                            channel_id=cid,
                        )
                    url = str(fb_res.get("url") or "").strip()
                    if url:
                        meta["facebook_url"] = url
                    results["facebook"] = {**fb_res, "via": "api", "scheduled_at": rfc3339_utc}
                except Exception as api_err:
                    logger.warning("Facebook API failed for %s (%s); trying Chrome CDP fallback.", reel_id, api_err)
                    if cid != channels.DEFAULT_CHANNEL_ID:
                        raise
                    fb_res = publish_all._publish_facebook_cdp(video_path, caption, rfc3339_utc)
                    url = str(fb_res.get("url") or "").strip()
                    if url:
                        meta["facebook_url"] = url
                    results["facebook"] = {**fb_res, "via": "cdp", "api_error": str(api_err)}

            elif plat == "instagram":
                if sched_ts:
                    # Exception agreed in design: hold temp video ONLY for scheduled IG.
                    reel_store.save_pending_ig_video(reel_id, video_path)
                    meta["pending_ig_video"] = True
                    meta["ig_scheduled_at"] = rfc3339_utc
                    meta["ig_caption"] = caption
                    results["instagram"] = {
                        "status": "scheduled_local_temp",
                        "scheduled_at": rfc3339_utc,
                        "via": "deferred_api_or_cdp",
                    }
                else:
                    ig_res = _publish_instagram_now(reel_id, video_path, caption, cid)
                    url = str(ig_res.get("url") or "").strip()
                    if url:
                        meta["instagram_url"] = url
                    results["instagram"] = ig_res

            elif plat == "tiktok":
                # TikTok: Chrome CDP only
                tt_res = publish_all._publish_tiktok(video_path, caption)
                url = str(tt_res.get("url") or "").strip()
                if url:
                    meta["tiktok_url"] = url
                results["tiktok"] = {**tt_res, "via": "cdp"}

        except Exception as exc:
            err_msg = str(exc)
            errors[plat] = err_msg
            results[plat] = {"error": err_msg}

    meta["publish_results"] = results
    meta["last_error"] = "; ".join(f"{k}: {v}" for k, v in errors.items()) if errors else None
    meta["status"] = _compute_status(meta, errors, norm_platforms)
    if not rfc3339_utc and reel_store.has_any_platform_url(meta):
        meta["published_at"] = reel_store.now_iso()
    saved = reel_store.save_reel(meta)
    return {
        "reel": saved,
        "results": results,
        "errors": errors,
        "ok": len(errors) == 0,
    }


def _publish_instagram_now(reel_id: str, video_path: str, caption: str, channel_id: str) -> Dict[str, Any]:
    """Publish to Instagram immediately via Graph API, falling back to Chrome CDP."""
    try:
        ig_res = meta_upload.upload_instagram_reel(video_path, caption, channel_id=channel_id)
        return {**ig_res, "via": "api"}
    except Exception as api_err:
        logger.warning("Instagram API failed for %s (%s); trying Chrome CDP fallback.", reel_id, api_err)
        if channel_id != channels.DEFAULT_CHANNEL_ID:
            raise
        ig_res = publish_all._publish_instagram_cdp(video_path, caption)
        return {**ig_res, "via": "cdp", "api_error": str(api_err)}


def reschedule_reel(
    reel_id: str,
    scheduled_at: str,
    platforms: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Reschedule a reel on the specified (or all scheduled/present) platforms."""
    meta = reel_store.read_reel(reel_id)
    cid = meta["channel_id"]
    _, rfc3339_utc, sched_ts = publish_all.parse_scheduled_at(scheduled_at, require_future=True)

    target_plats = publish_all.normalize_platforms(platforms, fmt=meta.get("format") or "reel") if platforms else [
        p for p, k in reel_store.PLATFORM_URL_KEYS.items() if meta.get(k)
    ]
    if meta.get("pending_ig_video") and "instagram" not in target_plats and (not platforms or "instagram" in target_plats):
        target_plats.append("instagram")

    results: Dict[str, Any] = {}
    errors: Dict[str, str] = {}

    for plat in target_plats:
        try:
            if plat == "youtube":
                yt_url = meta.get("youtube_url")
                if not yt_url:
                    results["youtube"] = {"skipped": True, "reason": "no_youtube_url"}
                    continue
                results["youtube"] = youtube_upload.reschedule_video(yt_url, rfc3339_utc, channel_id=cid)

            elif plat == "facebook":
                fb_url = meta.get("facebook_url")
                if not fb_url:
                    results["facebook"] = {"skipped": True, "reason": "no_facebook_url"}
                    continue
                results["facebook"] = meta_upload.reschedule_facebook_video(fb_url, sched_ts, channel_id=cid)

            elif plat == "instagram":
                if meta.get("pending_ig_video"):
                    meta["ig_scheduled_at"] = rfc3339_utc
                    results["instagram"] = {"via": "local_temp_queue", "scheduled_at": rfc3339_utc}
                else:
                    raise RuntimeError("Instagram does not support rescheduling already-published posts via API.")

            elif plat == "tiktok":
                raise RuntimeError("TikTok rescheduling requires manual edit in TikTok Studio (CDP).")

        except Exception as exc:
            errors[plat] = str(exc)
            results[plat] = {"error": str(exc)}

    if not errors or len(errors) < len(target_plats):
        meta["scheduled_at"] = rfc3339_utc
        meta["status"] = "scheduled"
    meta["last_error"] = "; ".join(f"{k}: {v}" for k, v in errors.items()) if errors else None
    saved = reel_store.save_reel(meta)
    return {"reel": saved, "results": results, "errors": errors, "ok": len(errors) == 0}


class NotUploadedToYouTubeError(RuntimeError):
    """Raised when attempting to delete a reel that has no YouTube URL."""


class MissingYouTubeScopeError(PermissionError):
    """Raised when the channel's YouTube OAuth token lacks youtube.force-ssl."""


def delete_youtube_video_only(reel_id: str, *, confirm: bool = False) -> Dict[str, Any]:
    """Delete a reel's YouTube video via videos.delete while preserving the rest of the record.

    After success:
      - ``publish_results.youtube.status = "deleted"``
      - ``scheduled_at = None``
      - All other fields and cover image remain unchanged.
    """
    if confirm is not True:
        raise ValueError("confirm=true is required to delete a YouTube video.")

    meta = reel_store.read_reel(reel_id)
    yt_url = str(meta.get("youtube_url") or "").strip()
    if not yt_url:
        raise NotUploadedToYouTubeError(f"Reel '{reel_id}' is not uploaded to YouTube.")

    cid = meta["channel_id"]
    if not youtube_upload.has_comments_scope(cid):
        raise MissingYouTubeScopeError(
            f"YouTube token for channel '{cid}' lacks required scope "
            f"'{youtube_upload.COMMENTS_SCOPE}'. Re-authorize the channel first."
        )

    del_res = youtube_upload.delete_video(yt_url, channel_id=cid)
    vid = str(del_res.get("video_id") or youtube_upload.extract_youtube_video_id(yt_url) or "")

    pr = dict(meta.get("publish_results") or {})
    yt_pr = dict(pr.get("youtube") or {})
    yt_pr["status"] = "deleted"
    yt_pr["deleted_at"] = reel_store.now_iso()
    if vid:
        yt_pr["video_id"] = vid
    pr["youtube"] = yt_pr
    meta["publish_results"] = pr
    meta["scheduled_at"] = None
    reel_store.save_reel(meta)

    return {"youtube_video_id": vid, "deleted": True}


def delete_reel_platforms(
    reel_id: str,
    platforms: Optional[List[str]] = None,
    *,
    force_purge: bool = False,
) -> Dict[str, Any]:
    """Delete a reel from specific platforms (partial delete).

    If no platform URLs remain after deletion (or ``force_purge=True``), the
    reel record and cover file are deleted from the server.
    """
    meta = reel_store.read_reel(reel_id)
    cid = meta["channel_id"]
    if platforms:
        target_plats = publish_all.normalize_platforms(platforms, fmt=meta.get("format") or "reel")
    else:
        target_plats = [p for p, k in reel_store.PLATFORM_URL_KEYS.items() if meta.get(k)]
        if meta.get("pending_ig_video") and "instagram" not in target_plats:
            target_plats.append("instagram")

    results: Dict[str, Any] = {}
    errors: Dict[str, str] = {}

    for plat in target_plats:
        url = meta.get(reel_store.PLATFORM_URL_KEYS[plat])
        if plat == "instagram" and meta.get("pending_ig_video") and not url:
            reel_store.remove_pending_ig_video(reel_id)
            meta["pending_ig_video"] = False
            meta["ig_scheduled_at"] = None
            meta["ig_caption"] = None
            results["instagram"] = {"deleted": True, "via": "cancelled_local_temp"}
            continue
        if not url:
            results[plat] = {"skipped": True, "reason": "not_published"}
            continue
        try:
            if plat == "youtube":
                results["youtube"] = youtube_upload.delete_video(url, channel_id=cid)
            elif plat == "facebook":
                try:
                    results["facebook"] = meta_upload.delete_facebook_video(url, channel_id=cid)
                except Exception as api_err:
                    logger.warning("FB API delete failed for %s (%s); trying CDP fallback.", reel_id, api_err)
                    with job_queue.cdp_lock:
                        results["facebook"] = asyncio.run(_cdp_delete_url(url, "facebook"))
            elif plat == "instagram":
                ig_meta = (meta.get("publish_results") or {}).get("instagram") or {}
                media_ref = str(ig_meta.get("media_id") or ig_meta.get("id") or url)
                try:
                    results["instagram"] = meta_upload.delete_instagram_media(media_ref, channel_id=cid)
                except Exception as api_err:
                    logger.warning("IG API delete failed for %s (%s); trying CDP fallback.", reel_id, api_err)
                    with job_queue.cdp_lock:
                        results["instagram"] = asyncio.run(_cdp_delete_url(url, "instagram"))
            elif plat == "tiktok":
                with job_queue.cdp_lock:
                    results["tiktok"] = asyncio.run(_cdp_delete_url(url, "tiktok"))

            # Clear URL upon successful platform deletion
            meta = reel_store.clear_platform_url(reel_id, plat)
        except Exception as exc:
            errors[plat] = str(exc)
            results[plat] = {"error": str(exc)}

    purged = False
    remaining = [p for p, k in reel_store.PLATFORM_URL_KEYS.items() if meta.get(k)]
    if force_purge or (not remaining and not meta.get("pending_ig_video") and not errors):
        reel_store.delete_reel_dir(reel_id)
        purged = True

    return {
        "reel_id": reel_id,
        "results": results,
        "errors": errors,
        "remaining_platforms": [] if purged else remaining,
        "purged_from_server": purged,
        "ok": len(errors) == 0,
    }


def process_due_instagram_schedules() -> List[Dict[str, Any]]:
    """Find and publish any due Instagram reels holding a temp video, then delete the video."""
    now = datetime.now(timezone.utc)
    processed: List[Dict[str, Any]] = []
    for item in reel_store.list_reels():
        if not item.get("pending_ig_video"):
            continue
        due_raw = item.get("ig_scheduled_at") or item.get("scheduled_at")
        if not due_raw:
            continue
        try:
            iso_norm = due_raw[:-1] + "+00:00" if due_raw.endswith(("Z", "z")) else due_raw
            due_dt = datetime.fromisoformat(iso_norm)
            if due_dt.tzinfo is None:
                due_dt = due_dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if due_dt.astimezone(timezone.utc) > now:
            continue

        rid = item["reel_id"]
        vid_path = reel_store.ig_pending_video_path(rid)
        if not os.path.isfile(vid_path):
            item["pending_ig_video"] = False
            item["last_error"] = "Pending Instagram video file missing."
            reel_store.save_reel(item)
            continue

        caption = item.get("ig_caption") or _build_caption(item)
        cid = item["channel_id"]
        try:
            res = _publish_instagram_now(rid, vid_path, caption, cid)
            url = str(res.get("url") or "").strip()
            if url:
                item["instagram_url"] = url
            item["pending_ig_video"] = False
            item["ig_scheduled_at"] = None
            item["ig_caption"] = None
            item["published_at"] = reel_store.now_iso()
            item["last_error"] = None
            pr = dict(item.get("publish_results") or {})
            pr["instagram"] = res
            item["publish_results"] = pr
            item["status"] = "published"
            reel_store.save_reel(item)
            reel_store.remove_pending_ig_video(rid)
            processed.append({"reel_id": rid, "ok": True, "url": url})
        except Exception as exc:
            logger.error("Scheduled IG publish failed for %s: %s", rid, exc)
            item["last_error"] = f"instagram_schedule: {exc}"
            reel_store.save_reel(item)
            processed.append({"reel_id": rid, "ok": False, "error": str(exc)})
    return processed
