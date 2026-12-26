# Social Posts & Comments — YouTube Only (API-Only)

**Date:** 2026-12-21  
**Repo:** `/home/mohamed/reels-studio-kit`  
**Status:** Ready for approval (YouTube-only scope)  
**Source request:** Coder inbox `ci_81acc9390f82` (reply `cir_0df03f62cc7e`)

## Intent & Why
Today the studio publishes videos (`publish_all.py`) and syncs YouTube stats (`sync_youtube_stats`), but has no way to:
1. Draft, preview, approve, and manage a **YouTube teaser post before publishing** a rendered-but-unpublished reel (manual-ready copy + cover, since YouTube's public Data API has no Community/Posts endpoint).
2. Draft, preview, approve, and post a **top-level YouTube comment after publishing** (e.g., an engagement question for the viewer) with read-back verification, honest pin status, and durable receipts.

Every outbound comment or post stays strictly **per-item and explicitly approved** — nothing posts automatically on render or publish. Per Mohamed's decisions:
- **YouTube only** for now (Facebook, Instagram, and TikTok are discarded from v1 scope).
- **API-only with zero browser/CDP fallback anywhere.**

## Goals
1. **Durable per-reel sidecar store (`social_posts.py` -> `data/reels/<slug>/social_posts.json`)** modeled on `tester_reviews.py` and added to `small_keep` in `_cleanup_published_reel_disk_sync` (`reels_routes.py`), so drafts, approvals, and receipts survive post-publish disk cleanup.
2. **Draft -> Approve -> Send -> Verified Receipt workflow** for both **YouTube teaser drafts** (`kind: "teaser"`) and **YouTube comments** (`kind: "comment"`):
   - States: `draft` -> `approved` -> `sent` | `failed` | `unverified` | `unsupported`, or `cancelled` (from `draft`/`approved`/`failed`).
   - Sending requires `approved` (or retryable `failed` with the same approved `content_hash`) — never automatically on render/publish, and never directly from `draft`.
   - `sent`, `cancelled`, and `unsupported` are terminal. Sending a YouTube teaser returns `POST_UNSUPPORTED` (501) and flips `status` to `unsupported`, leaving text + cover readable/copyable for manual posting.
   - `unverified` (after `PUBLISH_UNVERIFIED`) is not auto-retryable in place — a new draft is required so retries cannot duplicate a comment the platform may have accepted.
   - Editing a `draft`/`approved`/`failed` item's text or cover resets `status` to `draft`, clears approval fields, and re-runs the brand-leak check.
   - All `social-items` routes **bypass `REEL_LOCKED`** (single-platform channels like `taaraf` lock immediately upon YouTube publish, which is exactly when comments are drafted/approved/sent).
   - Teasers: drafting for an already-published YouTube reel is allowed with `warning: "ALREADY_PUBLISHED"`; sending a `teaser` when `metadata.json` already has `youtube_url` returns `ALREADY_PUBLISHED` (HTTP 409).
3. **Cross-channel brand-leak gate** reusing `channels.get_other_channels_brand_markers(channel_id)` (same marker source as `reel_review.py`). Rejects cross-channel handles/domains/markers at **both** draft creation/update and send time with `CROSS_CHANNEL_BRAND_LEAK` (HTTP 400).
4. **Channel isolation & key-tier auth** matching existing endpoints (`_scoped_channel_id(request)` -> `CHANNEL_FORBIDDEN`, HTTP 403):
   - **Master key (`mohamed`)** and **channel-scoped keys (`chk_<cid>_...`, role `channel:<cid>`)** can `draft`, `edit`, `list`, `approve`, `send`, and `cancel` items strictly for their own channel *(Mohamed's decision: option 3)*.
   - A `taaraf` key cannot read, draft, approve, send, or cancel `doodle_twist` items and vice versa (`CHANNEL_FORBIDDEN`, HTTP 403).
   - **Agent-scoped keys (`agt_*`)** remain blocked (`ROLE_FORBIDDEN`, HTTP 403) from all `social-items` REST endpoints and MCP tools.
   - `approved_by` (and `created_by` / `sent_by`) are always **server-derived** from the authenticated key (`mohamed` or `channel:<cid>`), never caller-supplied.
   - Add `/reels/api/*/social-items` to `server.py` channel-scoped path handling and add the new MCP tools to `_allowed_scoped_tools` for `chk_*` channel keys (not `agt_*`).
5. **Non-YouTube platform guard (no Meta/TikTok code in v1):**
   - Requests targeting `facebook`, `instagram`, or `tiktok` return `PLATFORM_DISABLED` (HTTP 403) if that platform is OFF in the channel's `enabled_platforms`, or `PLATFORM_UNSUPPORTED` (HTTP 501) if enabled. No Meta/TikTok helpers are added in v1.
6. **YouTube comment API (`youtube_upload.py`):**
   - Add `COMMENTS_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"` to `FULL_SCOPES` (existing `load_credentials` passes `scopes=None`, so current tokens continue refreshing cleanly until re-authorized).
   - Expose `has_comments_scope(channel_id)` in `get_auth_status(channel_id)`.
   - Pre-flight identity lock: verify authenticated `UC...` channel ID matches `expected_youtube_channel_id` (same check as `upload_video` and `sync_channel_youtube_stats`) before posting.
   - Missing `youtube.force-ssl` scope returns `YOUTUBE_SCOPE_MISSING` (HTTP 403) with re-auth instructions (Settings or `python3 youtube_upload.py --channel <cid> --auth`).
   - Require `youtube_url` in `metadata.json` with a parseable video ID (`extract_youtube_video_id`), else `NOT_PUBLISHED` (HTTP 409).
   - Check `enabled_platforms.youtube` — if OFF, return `PLATFORM_DISABLED` (HTTP 403).
   - Post top-level comment via `commentThreads().insert(part="snippet", body=...)`, then **read back** via `comments().list(part="snippet", id=<comment_id>)` (fallback `commentThreads().list(part="snippet", id=<thread_id>)`) to verify the comment exists on the expected `videoId` and matches the authenticated channel ID before returning `verified: true`. If missing or mismatched, return `PUBLISH_UNVERIFIED` and mark `status: "unverified"`.
   - **Pinning:** Data API v3 does not expose comment pinning. Every sent YouTube comment receipt includes `pinned: false`, `pin_status: "PIN_MANUAL_REQUIRED"`, and the direct comment URL (`https://www.youtube.com/watch?v=<video_id>&lc=<comment_id>`) so Mohamed can pin it in one click. Never claim pinned when it is not.
7. **YouTube teaser/Community posts:** Public YouTube Data API v3 has no Community/Posts endpoint. Drafts can be created, brand-leak checked, previewed (text + cover asset path/URL), and approved so they are ready to copy/post manually; attempting to **send** returns `POST_UNSUPPORTED` (HTTP 501) along with the ready-to-copy payload and cover URL, setting `status: "unsupported"`. No CDP/browser fallback.
8. **Idempotency & anti-stale receipt protection:**
   - Compute deterministic `idempotency_key = sha256(channel_id + ":" + reel_id + ":" + kind + ":" + platform + ":" + normalized_text + ":" + cover_hash + ":" + normalized_scheduled_for)`.
   - Re-sending an item whose `idempotency_key` already has a verified `sent` receipt for the same reel returns the existing receipt with `deduplicated: true` (HTTP 200) instead of posting a duplicate.
   - Cross-reel duplicate URL/ID scanning: scan `social_posts.json` across other reels; if YouTube returns a comment/thread ID or URL already recorded on another reel, reject with `PUBLISH_UNVERIFIED`, mark `status: "unverified"`, and do not record it as verified.
9. **HTTP API & MCP tools** following existing `reels_routes.py` / `reels_mcp.py` / `reels_capabilities.py` conventions:
   - `POST /reels/api/{reel_id}/social-items` — create a `teaser` or `comment` draft (`platform` defaults to `"youtube"`).
   - `GET /reels/api/{reel_id}/social-items` — list drafts/receipts (filterable by `kind`, `platform`, `status`).
   - `PATCH /reels/api/{reel_id}/social-items/{item_id}` — edit a `draft`/`approved`/`failed` item; resets approval if text/cover changes and re-runs brand-leak check.
   - `POST /reels/api/{reel_id}/social-items/{item_id}/approve` — mark a `draft` as `approved` with server-derived `approved_by` and `approved_at`. Refused on `CROSS_CHANNEL_BRAND_LEAK` or terminal status.
   - `POST /reels/api/{reel_id}/social-items/{item_id}/send` — execute API send for an `approved` (or retryable `failed`) item. Supports `dry_run=true` without network calls. Named errors: `ITEM_NOT_APPROVED`, `ALREADY_PUBLISHED`, `PLATFORM_DISABLED`, `PLATFORM_UNSUPPORTED`, `POST_UNSUPPORTED`, `YOUTUBE_SCOPE_MISSING`, `NOT_PUBLISHED`, `CROSS_CHANNEL_BRAND_LEAK`, `PUBLISH_UNVERIFIED`, `CHANNEL_FORBIDDEN`, `ROLE_FORBIDDEN`.
   - `POST /reels/api/{reel_id}/social-items/{item_id}/cancel` — cancel a `draft`, `approved`, or `failed` item.
   - MCP tools: `draft_social_post`, `draft_social_comment`, `update_social_item`, `list_social_items`, `approve_social_item`, `send_social_item`, `cancel_social_item`, plus `post_youtube_comment(reel_id, item_id, dry_run=false)` as a strict alias of `send_social_item` requiring an already-approved YouTube comment `item_id` (never auto-approves).
   - Update `reels_capabilities.py` to declare `social_posts` (YouTube-only, API-only policy) and bump `STUDIO_VERSION`.

## Non-Goals
- **No Facebook, Instagram, or TikTok code** in v1 (do not touch `meta_upload.py`, `publish_all.py`, or `api_serve_public_tmp`).
- **Zero browser/CDP automation** for YouTube Community posts or comment pinning.
- **No background auto-send daemon/scheduler.**
- **No auto-posting** on render or publish completion.
- **No Studio UI redesign** in this change (API + MCP first).
- **No editing or deleting already-sent YouTube comments.**

## Anti-Goals (Failure Modes to Explicitly Prevent)
- Posting to the wrong YouTube channel or leaking another channel's handle/domain/branding (`taaraf` vs `doodle_twist`).
- Silently falling back to Chrome CDP `:9223` or faking a success/pin receipt.
- Sending a draft without an explicit `approve` step recorded on that exact text/cover hash.
- Duplicate comments on retry.
- Losing receipts during `_cleanup_published_reel_disk_sync`.
- Breaking existing YouTube uploads/analytics tokens that do not yet have `youtube.force-ssl`.

## Constraints
- Existing tokens (`credentials/channels/{taaraf,doodle_twist}/yt_token.json`) only have `youtube.upload`, `youtube.readonly`, `yt-analytics.readonly`. Keep `load_credentials` using `scopes=None` so existing tokens keep working until Mohamed re-authorizes each channel.
- Reuse `channels.get_other_channels_brand_markers(channel_id)`, `channels.get_channel(channel_id)`, `youtube_upload.extract_youtube_video_id`, `youtube_upload.fetch_authenticated_channel_info`, and `_scoped_channel_id(request)` / `_channel_forbidden_response(...)`.
- All outbound YouTube API calls must be mockable cleanly in pytest (no live API calls in unit tests).

## Approaches Considered
1. **YouTube API-only + manual-ready fallback *(Picked by Mohamed)***
   - Pure YouTube Data API v3 (`youtube.force-ssl`) for comments with read-back verification + `PIN_MANUAL_REQUIRED`; `POST_UNSUPPORTED` with copy-ready text + cover for YouTube Community teasers; FB/IG/TikTok dropped from v1.
   - *Trade-off:* Smallest, sharpest surface; zero browser fragility or cross-channel CDP risk; Meta/TikTok can be added cleanly later if/when those platforms are turned ON.
2. **Multi-platform API-only (YouTube + Meta + TikTok guards)**
   - Rejected: unnecessary Meta/TikTok scope right now while both channels are YouTube-only.
3. **API + Chrome CDP (either `taaraf`-only or per-channel profiles)**
   - Rejected: fragile Studio DOM automation and cross-channel CDP risk.

## Decisions Made by Mohamed
- **YouTube only** for v1 (discard Facebook, Instagram, TikTok).
- **API-only** architecture with **zero browser/CDP fallback**.
- Per-item explicit approval gate (`draft -> approve -> send`) — no auto-posting.
- Key-tier auth (option 3): both master key (`mohamed`) and channel-scoped keys (`chk_*`) can `draft`, `edit`, `list`, `approve`, `send`, and `cancel` strictly for their own channel; `agt_*` stays blocked.

## Builder Calls Settled From Review
- `post_youtube_comment(reel_id, item_id, dry_run=false)` strictly requires an already-approved YouTube comment `item_id` (no one-shot auto-approve); added `update_social_item` and `cancel_social_item` MCP tools.
- `approved_by` / `created_by` / `sent_by` are always server-derived from the authenticated key (`mohamed` or `channel:<cid>`).
- All `social-items` routes bypass `REEL_LOCKED`; teaser send returns `ALREADY_PUBLISHED` (409) when `youtube_url` already exists in `metadata.json` (draft allowed with warning).
- `idempotency_key` includes `cover_hash` and `scheduled_for`; `sent`/`cancelled`/`unsupported` are terminal, `failed` is retryable in place for the same approved `content_hash`, and `unverified` requires a new draft.
- Non-YouTube requests return `PLATFORM_DISABLED` (403) when OFF in `enabled_platforms`, else `PLATFORM_UNSUPPORTED` (501).

## What's Left to the Builder
- Exact internal schema fields of `social_posts.json` (must record `id`, `reel_id`, `channel_id`, `kind` [`teaser`|`comment`], `platform`, `text`, `content_hash`, `cover_file`, `cover_hash`, `scheduled_for`, `status`, `idempotency_key`, `created_by`, `approved_by`, `approved_at`, `sent_by`, `receipt` [`id`, `url`, `thread_id`, `verified`, `pinned`, `pin_status`, `sent_at`], `error_code`, `error`, `created_at`, `updated_at`, `history`).
- Cover image resolution priority (`cover.*` -> `thumb.*` -> `post.*`, matching `publish_all._find_thumb`).
- Exact pytest test module structure (`tests/test_social_posts.py`).
- Final wording of human-readable error messages alongside the stable `error_code` constants.
- Updating `reels_routes.py` `_cleanup_published_reel_disk_sync` `small_keep` tuple to include `"social_posts.json"`.
