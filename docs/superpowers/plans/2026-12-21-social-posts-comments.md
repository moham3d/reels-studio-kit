# Social Posts & Comments (YouTube-Only, API-Only) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an API-only, approval-gated YouTube teaser-draft and YouTube comment workflow (`draft -> approve -> send -> verified receipt`) with durable per-reel storage, brand-leak gating, channel isolation, idempotency, REST routes, and MCP tools.

**Architecture:** A new `social_posts.py` module owns the durable `data/reels/<slug>/social_posts.json` sidecar store, state machine, brand-leak check, idempotency key, cross-reel duplicate check, and send orchestration. `youtube_upload.py` gains `youtube.force-ssl` scope tracking and `post_youtube_comment(...)` with `UC...` identity lock and read-back verification (`PIN_MANUAL_REQUIRED`). `reels_routes.py` exposes 6 REST routes bypassing `REEL_LOCKED` and preserves `social_posts.json` in `_cleanup_published_reel_disk_sync`; `reels_mcp.py` exposes the matching MCP tools (plus `post_youtube_comment` requiring an approved `item_id`); `reels_capabilities.py` advertises the feature and bumps `STUDIO_VERSION` to `"4.13"`.

**Tech Stack:** Python 3.11, FastAPI, google-api-python-client (YouTube Data API v3), pytest.

**Spec:** `docs/superpowers/specs/2026-12-21-social-posts-comments-design.md`

## Global Constraints
- **YouTube only** in v1: do NOT modify `meta_upload.py`, `publish_all.py`, or `api_serve_public_tmp`. Non-YouTube platforms (`facebook`, `instagram`, `tiktok`) return `PLATFORM_DISABLED` (403) when OFF in `enabled_platforms`, else `PLATFORM_UNSUPPORTED` (501).
- **Zero browser/CDP fallback** anywhere for teasers or comment pinning.
- Existing `yt_token.json` files lack `youtube.force-ssl`; keep `load_credentials` passing `scopes=None` so existing uploads/analytics continue refreshing cleanly.
- Auth tier (option 3): master key (`mohamed`) and channel-scoped keys (`chk_<cid>_...`, role `channel:<cid>`) may `draft`, `edit`, `list`, `approve`, `send`, and `cancel` strictly for their own channel (`CHANNEL_FORBIDDEN`, 403). `agt_*` keys (`muse`, `instinct`, `gemini`) stay blocked (`ROLE_FORBIDDEN`, 403).
- Audit fields (`created_by`, `approved_by`, `sent_by`) are always **server-derived** from the authenticated key (`mohamed` or `channel:<cid>`), never caller-supplied.
- All `social-items` routes **bypass `REEL_LOCKED`**.
- Pinning is always honest: `pinned: False`, `pin_status: "PIN_MANUAL_REQUIRED"`, and `url: "https://www.youtube.com/watch?v=<video_id>&lc=<comment_id>"`.
- All outbound YouTube API calls must be mockable in pytest (zero live API calls in tests).
- Test command prefix: `.venv/bin/pytest` (working directory `/home/mohamed/reels-studio-kit`).

## Review Focus
1. **Empty/whitespace-only or oversized text** on draft creation/update — reject cleanly with HTTP 400 (`INVALID_TEXT`) rather than creating blank or 15k-char comments.
2. **Comment read-back returns a comment on a different `videoId` or different `authorChannelId`** — must return `PUBLISH_UNVERIFIED` and set `status: "unverified"` (never `verified: true`).
3. **Editing a `failed` or `approved` item with unchanged text/cover vs changed text/cover** — unchanged edits must not wipe approval; changed text/cover must reset `status` to `"draft"`, clear `approved_by`/`approved_at`, and re-run brand-leak checks.
4. **Caller passing `approved_by: "mohamed"` in JSON body from a `chk_taaraf_...` key** — server must ignore caller value and record `approved_by: "channel:taaraf"`.
5. **Re-sending a YouTube comment whose `metadata.json` lost `youtube_url` vs already has a verified receipt with the same `idempotency_key`** — idempotency dedup returns the existing verified receipt (`deduplicated: true`) without failing or calling YouTube; a fresh un-sent comment without `youtube_url` fails with `NOT_PUBLISHED` (409).

---

### Task 1: YouTube comment scope & API client (`youtube_upload.py`)

**Files:**
- Modify: `youtube_upload.py` (`FULL_SCOPES`, `get_auth_status`, add `COMMENTS_SCOPE`, `has_comments_scope`, `post_youtube_comment`)
- Create: `tests/test_social_posts.py` (YouTube client unit tests)

**Interfaces:**
- Consumes: existing `youtube_upload.get_token_scopes(channel_id)`, `get_service(channel_id)`, `fetch_authenticated_channel_info(yt)`, `channels.assert_youtube_channel_unique`, `channels.get_channel`, `channels.ChannelError`.
- Produces:
  - `COMMENTS_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"`
  - `has_comments_scope(channel_id: Optional[str] = None) -> bool`
  - `get_auth_status(...)` adds `"has_comments_scope": COMMENTS_SCOPE in scopes`
  - `post_youtube_comment(video_id: str, text: str, channel_id: str = channels.DEFAULT_CHANNEL_ID, *, service: Any = None) -> Dict[str, Any]`
    - Raises `channels.ChannelError` with codes:
      - `YOUTUBE_SCOPE_MISSING` (status 403) when `service is None` and `has_comments_scope(cid)` is `False`
      - `YOUTUBE_CHANNEL_MISMATCH` (status 409) when authenticated `UC...` ID != `expected_youtube_channel_id`
      - `INVALID_TEXT` (status 400) when `text.strip()` is empty or > 10000 chars
      - `PUBLISH_UNVERIFIED` (status 502) when insert returns no ID or read-back fails / mismatches `videoId` or `authorChannelId` (includes `extra={"receipt": ...}` with `verified=False` and partial `id`/`thread_id` if returned)
    - Returns `{"id": comment_id, "thread_id": thread_id, "video_id": video_id, "channel_id": cid, "youtube_channel_id": info["id"], "url": f"https://www.youtube.com/watch?v={video_id}&lc={comment_id}", "verified": True, "pinned": False, "pin_status": "PIN_MANUAL_REQUIRED"}`

- [ ] **Step 1: Write failing tests in `tests/test_social_posts.py`**

```python
import pytest
import channels
import youtube_upload


def test_comments_scope_in_full_scopes_and_auth_status(monkeypatch):
    assert youtube_upload.COMMENTS_SCOPE == "https://www.googleapis.com/auth/youtube.force-ssl"
    assert youtube_upload.COMMENTS_SCOPE in youtube_upload.FULL_SCOPES
    monkeypatch.setattr(youtube_upload, "get_token_scopes", lambda cid=None: ["https://www.googleapis.com/auth/youtube.upload"])
    monkeypatch.setattr(youtube_upload, "has_credentials", lambda cid=None: True)
    assert youtube_upload.has_comments_scope("taaraf") is False
    monkeypatch.setattr(youtube_upload.os.path, "isfile", lambda p: "yt_token.json" in p)
    st = youtube_upload.get_auth_status("taaraf")
    assert st["has_comments_scope"] is False


def test_post_youtube_comment_rejects_missing_scope(monkeypatch):
    monkeypatch.setattr(youtube_upload, "has_comments_scope", lambda cid=None: False)
    with pytest.raises(channels.ChannelError) as exc:
        youtube_upload.post_youtube_comment("abc12345678", "Question?", channel_id="taaraf")
    assert exc.value.code == "YOUTUBE_SCOPE_MISSING"
    assert exc.value.status_code == 403


def test_post_youtube_comment_verifies_readback_and_reports_manual_pin(monkeypatch):
    # Fake YT service returning matching UC id, comment id, thread id, videoId, and authorChannelId
    fake_yt = _FakeYouTube(
        uc_id="UC_TAARAF_TEST",
        comment_id="UgzTestComment1",
        thread_id="UgzTestThread1",
        readback_video_id="abc12345678",
        readback_author_uc="UC_TAARAF_TEST",
    )
    monkeypatch.setattr(youtube_upload, "has_comments_scope", lambda cid=None: True)
    monkeypatch.setattr(channels, "get_channel", lambda cid: {"youtube_defaults": {"expected_youtube_channel_id": "UC_TAARAF_TEST"}})
    monkeypatch.setattr(channels, "assert_youtube_channel_unique", lambda cid, uc: None)
    res = youtube_upload.post_youtube_comment("abc12345678", "Which cave was deeper?", channel_id="taaraf", service=fake_yt)
    assert res["verified"] is True
    assert res["id"] == "UgzTestComment1"
    assert res["thread_id"] == "UgzTestThread1"
    assert res["pinned"] is False
    assert res["pin_status"] == "PIN_MANUAL_REQUIRED"
    assert res["url"] == "https://www.youtube.com/watch?v=abc12345678&lc=UgzTestComment1"


def test_post_youtube_comment_rejects_mismatched_readback_video_or_author(monkeypatch):
    # Review Focus #2: mismatched videoId or authorChannelId must raise PUBLISH_UNVERIFIED
    fake_yt = _FakeYouTube(
        uc_id="UC_TAARAF_TEST",
        comment_id="UgzBad1",
        thread_id="UgzThreadBad1",
        readback_video_id="WRONG_VIDEO",
        readback_author_uc="UC_TAARAF_TEST",
    )
    monkeypatch.setattr(youtube_upload, "has_comments_scope", lambda cid=None: True)
    monkeypatch.setattr(channels, "get_channel", lambda cid: {"youtube_defaults": {"expected_youtube_channel_id": "UC_TAARAF_TEST"}})
    monkeypatch.setattr(channels, "assert_youtube_channel_unique", lambda cid, uc: None)
    with pytest.raises(channels.ChannelError) as exc:
        youtube_upload.post_youtube_comment("abc12345678", "Hello?", channel_id="taaraf", service=fake_yt)
    assert exc.value.code == "PUBLISH_UNVERIFIED"
```

Include a `_FakeYouTube` test double in `tests/test_social_posts.py` implementing `.channels().list().execute()`, `.commentThreads().insert().execute()`, `.comments().list().execute()`, and `.commentThreads().list().execute()`.

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv/bin/pytest tests/test_social_posts.py -v`
Expected: FAIL (`AttributeError: module 'youtube_upload' has no attribute 'COMMENTS_SCOPE'`)

- [ ] **Step 3: Implement `COMMENTS_SCOPE`, `has_comments_scope`, `get_auth_status` field, and `post_youtube_comment` in `youtube_upload.py`**

- Add `COMMENTS_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"` and include it in `FULL_SCOPES` (keep `load_credentials` using `scopes=None`).
- Add `has_comments_scope(channel_id: Optional[str] = None) -> bool` and expose `"has_comments_scope": COMMENTS_SCOPE in scopes` in `get_auth_status`.
- Implement `post_youtube_comment(video_id, text, channel_id=..., *, service=None)`: validate `video_id` & `text` (`1..10000` chars), check scope when `service is None`, verify `fetch_authenticated_channel_info(yt)` matches `expected_youtube_channel_id` and `assert_youtube_channel_unique`, call `yt.commentThreads().insert(part="snippet", body={"snippet": {"videoId": vid, "topLevelComment": {"snippet": {"textOriginal": cleaned_text}}}}).execute()`, extract `thread_id` and `comment_id` (`snippet.topLevelComment.id`), read back via `yt.comments().list(part="snippet", id=comment_id).execute()` (if empty, try `yt.commentThreads().list(part="snippet", id=thread_id).execute()`), verify returned comment's `videoId` (when present on snippet or thread) equals `vid` and `authorChannelId.value` equals `info["id"]`, else raise `PUBLISH_UNVERIFIED` with partial receipt in `extra`.

- [ ] **Step 4: Run tests to verify pass**

Run: `.venv/bin/pytest tests/test_social_posts.py tests/test_multi_channel.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add youtube_upload.py tests/test_social_posts.py
git commit -m "feat: add youtube.force-ssl scope and verified post_youtube_comment"
```

---

### Task 2: Durable social items store & state machine (`social_posts.py`)

**Files:**
- Create: `social_posts.py`
- Test: `tests/test_social_posts.py`

**Interfaces:**
- Consumes: `channels.get_channel`, `channels.get_other_channels_brand_markers`, `youtube_upload.extract_youtube_video_id`, `youtube_upload.post_youtube_comment`.
- Produces:
  - `SOCIAL_POSTS_FILENAME = "social_posts.json"`
  - `SocialPostError(Exception)` with `.code: str`, `.message: str`, `.status_code: int`, `.extra: dict`
  - `VALID_KINDS = ("teaser", "comment")`
  - `VALID_PLATFORMS = ("youtube", "facebook", "instagram", "tiktok")`
  - `VALID_STATUSES = ("draft", "approved", "sent", "failed", "unverified", "unsupported", "cancelled")`
  - `create_social_item(reel_id, payload, *, actor, reels_dir=None) -> Dict[str, Any]`
  - `list_social_items(reel_id, *, kind=None, platform=None, status=None, reels_dir=None) -> Dict[str, Any]`
  - `get_social_item(reel_id, item_id, *, reels_dir=None) -> Dict[str, Any]`
  - `update_social_item(reel_id, item_id, payload, *, actor, reels_dir=None) -> Dict[str, Any]`
  - `approve_social_item(reel_id, item_id, *, actor, reels_dir=None) -> Dict[str, Any]`
  - `cancel_social_item(reel_id, item_id, *, actor, reels_dir=None) -> Dict[str, Any]`
  - `send_social_item(reel_id, item_id, *, actor, dry_run=False, reels_dir=None, yt_poster=None) -> Dict[str, Any]`
  - `find_brand_leaks(channel_id, text) -> List[str]`

- [ ] **Step 1: Add failing tests for `social_posts.py` in `tests/test_social_posts.py`**

Cover all spec behaviors and Review Focus items #1, #3, #5:
- `test_brand_leak_rejected_on_draft_and_send`: `doodle_twist` draft containing `@taaraf.eg` or `taaraf` marker raises `CROSS_CHANNEL_BRAND_LEAK` (400).
- `test_empty_and_oversized_text_rejected`: `""`, `"   "`, and `"x" * 10001` raise `INVALID_TEXT` (400). (Review Focus #1)
- `test_non_youtube_platform_returns_disabled_or_unsupported`: `facebook` when OFF -> `PLATFORM_DISABLED` (403); when mocked ON -> `PLATFORM_UNSUPPORTED` (501).
- `test_teaser_draft_warns_when_published_and_send_blocks_already_published`: draft on reel with `youtube_url` includes `"ALREADY_PUBLISHED"` in `warnings`; approving and sending raises `ALREADY_PUBLISHED` (409).
- `test_teaser_send_returns_post_unsupported_and_marks_terminal`: unpublished reel teaser draft -> approve -> send raises `POST_UNSUPPORTED` (501), sets `status: "unsupported"` with copy-ready payload (`text`, `cover_file`, `cover_url`), and a subsequent send refuses.
- `test_edit_resets_approval_only_when_content_changes`: editing `scheduled_for` or identical text preserves `approved`; changing `text` resets to `draft` and clears `approved_by`/`approved_at`. (Review Focus #3)
- `test_send_requires_approval_and_ignores_caller_actor`: sending a `draft` raises `ITEM_NOT_APPROVED` (409); `create`/`approve` always store the server-passed `actor` even if payload contains `approved_by: "mohamed"`.
- `test_comment_send_idempotent_even_if_metadata_loses_url`: sending same `idempotency_key` after a verified `sent` receipt returns `{"deduplicated": True, "item": ...}` without invoking `yt_poster` even if `youtube_url` is subsequently removed from `metadata.json`; fresh unsent comment without `youtube_url` raises `NOT_PUBLISHED` (409). (Review Focus #5)
- `test_cross_reel_duplicate_comment_id_marks_unverified_and_blocks_retry`: if another reel's `social_posts.json` already holds `receipt.id == "UgzDup1"`, send raises `PUBLISH_UNVERIFIED` (502), marks `status: "unverified"`, and re-send refuses (`ITEM_UNVERIFIED`, 409).
- `test_failed_comment_retryable_in_place`: transient exception from `yt_poster` sets `status: "failed"`; re-sending with the same approved `content_hash` succeeds and transitions to `"sent"`.
- `test_dry_run_validates_without_calling_yt_poster`: `dry_run=True` returns `{"dry_run": True, "would_send": True, "video_id": ..., "item": ...}` with `status` still `"approved"` and zero poster calls.
- `test_cancel_blocks_terminal_and_allows_unsent`: cancelling `draft`/`approved`/`failed` sets `cancelled`; cancelling `sent` raises `ITEM_TERMINAL` (409).

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv/bin/pytest tests/test_social_posts.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'social_posts'`)

- [ ] **Step 3: Implement `social_posts.py`**

Key exact behaviors:
- Thread-safe atomic JSON write (`threading.Lock` + `.tmp` + `os.replace`) matching `tester_reviews.py`.
- `cover_file` defaults via `cover.*` -> `thumb.*` -> `post.*` lookup in the reel dir (if `kind == "teaser"`), with `cover_hash = sha256(bytes)[:16]` (or `""`).
- `normalized_text = " ".join(text.strip().split())`
- `content_hash = sha256(f"{kind}|{platform}|{normalized_text}|{cover_hash}")[:16]`
- `idempotency_key = sha256(f"{channel_id}:{reel_id}:{kind}:{platform}:{normalized_text}:{cover_hash}:{normalized_scheduled_for}")[:24]`
- Non-YouTube platform check on `send` (and optionally flag on `create`? Keep draft creation allowed for `youtube`; reject unknown platforms with `INVALID_PLATFORM` 400; for `facebook`/`instagram`/`tiktok`, return `PLATFORM_DISABLED` (403) if OFF in `channels.get_channel(cid)["enabled_platforms"]` else `PLATFORM_UNSUPPORTED` (501)).
- Brand-leak scan: `find_brand_leaks(channel_id, text)` checks `channels.get_other_channels_brand_markers(channel_id)` case-insensitively.
- `send_social_item`:
  1. Look up item; check terminal `sent` / `idempotency_key` match across this reel's items -> return `{"deduplicated": True, "item": existing_sent}` immediately.
  2. Reject `unverified` (`ITEM_UNVERIFIED`, 409), `unsupported` (`POST_UNSUPPORTED`, 501), `cancelled` (`ITEM_TERMINAL`, 409), `draft` (`ITEM_NOT_APPROVED`, 409).
  3. Re-run `find_brand_leaks` (`CROSS_CHANNEL_BRAND_LEAK`, 400).
  4. Check platform enabled (`PLATFORM_DISABLED`, 403) and YouTube-only (`PLATFORM_UNSUPPORTED`, 501).
  5. If `kind == "teaser"`: check `youtube_url` absent (`ALREADY_PUBLISHED`, 409). Unless `dry_run=True`, set `status = "unsupported"`, append history, save, and raise `SocialPostError("POST_UNSUPPORTED", ..., 501, extra={"item": item, "manual_copy": {"text": item["text"], "cover_file": item["cover_file"], "cover_url": ...}})`.
  6. If `kind == "comment"`: require `youtube_url` with valid `video_id` via `extract_youtube_video_id` (`NOT_PUBLISHED`, 409). If `dry_run=True`, return `{"dry_run": True, "would_send": True, "video_id": video_id, "item": item}`.
  7. Invoke `yt_poster` (default `youtube_upload.post_youtube_comment`). On `ChannelError`:
     - `PUBLISH_UNVERIFIED`: persist `status = "unverified"`, partial receipt, error -> re-raise as `SocialPostError("PUBLISH_UNVERIFIED", ..., 502, extra=...)`.
     - `YOUTUBE_SCOPE_MISSING` / `YOUTUBE_CHANNEL_MISMATCH`: persist error, keep `status = "approved"` or `"failed"`? Keep `"failed"` (retryable after re-auth) -> re-raise `SocialPostError`.
     - Generic exception: persist `status = "failed"`, error -> re-raise `SocialPostError("SEND_FAILED", ..., 502)`.
  8. Scan all other reels' `social_posts.json` for matching `receipt.id`, `receipt.thread_id`, or `receipt.url`. If duplicate found -> set `status = "unverified"`, `receipt.verified = False`, raise `SocialPostError("PUBLISH_UNVERIFIED", ..., 502, extra={"duplicate_of": other_reel})`.
  9. Persist `status = "sent"`, `sent_by = actor`, `receipt` with `sent_at`, append history, return `{"deduplicated": False, "item": item}`.

- [ ] **Step 4: Run tests to verify pass**

Run: `.venv/bin/pytest tests/test_social_posts.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add social_posts.py tests/test_social_posts.py
git commit -m "feat: add durable YouTube-only social_posts store and workflow"
```

---

### Task 3: REST routes & publish-cleanup preservation (`reels_routes.py`)

**Files:**
- Modify: `reels_routes.py:4016` (add `"social_posts.json"` to `small_keep`)
- Modify: `reels_routes.py:7950+` (add 6 routes right after `api_update_recommendation_status`, before MCP router extend)
- Test: `tests/test_social_posts.py`

**Interfaces:**
- Consumes: `social_posts.*`, `_sanitize_reel_id`, `_reel_dir`, `_resolve_request_scoped_channel`, `_agent_role`, `_channel_forbidden_response`, `_reel_channel_id_from_meta`, `channels.ChannelError`.
- Produces HTTP endpoints:
  - `GET /reels/api/{reel_id}/social-items` (`?kind=&platform=&status=`)
  - `POST /reels/api/{reel_id}/social-items`
  - `PATCH /reels/api/{reel_id}/social-items/{item_id}`
  - `POST /reels/api/{reel_id}/social-items/{item_id}/approve`
  - `POST /reels/api/{reel_id}/social-items/{item_id}/send` (JSON body optional `{"dry_run": bool}`)
  - `POST /reels/api/{reel_id}/social-items/{item_id}/cancel`

- [ ] **Step 1: Write failing REST + cleanup tests in `tests/test_social_posts.py`**

Using FastAPI `TestClient` against `server.app` (with `REELS_BASE` / temp dirs & mocked YouTube poster):
- `test_cleanup_preserves_social_posts_json`: run `_cleanup_published_reel_disk_sync` on a published reel with `social_posts.json` and assert `social_posts.json` survives and is in `kept_files`.
- `test_rest_social_items_bypass_reel_locked`: reel marked `locked: True` / published allows `POST` comment draft, `approve`, `send`, and `GET` list without `423 REEL_LOCKED`.
- `test_rest_channel_isolation_and_server_derived_actor`: `chk_taaraf` key gets `403 CHANNEL_FORBIDDEN` on a `doodle_twist` reel; on a `taaraf` reel, passing `{"approved_by": "mohamed"}` in approve body still records `"channel:taaraf"`. (Review Focus #4)
- `test_rest_agt_key_blocked`: `agt_muse` key gets `403 ROLE_FORBIDDEN` on `GET`/`POST /reels/api/{reel_id}/social-items`.

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv/bin/pytest tests/test_social_posts.py -k "cleanup_preserves or rest_" -v`
Expected: FAIL (404 / missing `social_posts.json`)

- [ ] **Step 3: Edit `reels_routes.py`**

- Add `"social_posts.json"` to the `small_keep` tuple in `_cleanup_published_reel_disk_sync` (`reels_routes.py:4016`).
- Add a shared helper `_check_reel_channel_access(slug, request)` that loads `metadata.json`, computes `reel_cid = _reel_channel_id_from_meta(meta)`, checks `scoped_cid = _resolve_request_scoped_channel(request)` -> returns `_channel_forbidden_response(...)` on mismatch (or 404 JSON if reel dir missing).
- Add the 6 routes (`api_list_social_items`, `api_create_social_item`, `api_update_social_item`, `api_approve_social_item`, `api_send_social_item`, `api_cancel_social_item`). Never call `_assert_reel_unlocked`. Map `SocialPostError` to JSON `{"error": exc.message, "code": exc.code, "error_code": exc.code, **exc.extra}` with `exc.status_code`. Derive `actor = _agent_role(request) or "mohamed"`.

- [ ] **Step 4: Run tests to verify pass**

Run: `.venv/bin/pytest tests/test_social_posts.py tests/test_cleanup_and_reset.py tests/test_reel_lock.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add reels_routes.py tests/test_social_posts.py
git commit -m "feat: add social-items REST routes and preserve receipts on cleanup"
```

---

### Task 4: MCP tools & capabilities bump (`reels_mcp.py`, `reels_capabilities.py`)

**Files:**
- Modify: `reels_mcp.py` (`MCP_TOOLS_SPEC` and `_dispatch_mcp_tool`)
- Modify: `reels_capabilities.py` (`STUDIO_VERSION = "4.13"` and add `SERVER_CAPABILITIES["social_posts"]`)
- Test: `tests/test_social_posts.py`

**Interfaces:**
- Consumes: `social_posts.*`, `_rr._reel_dir`, `_rr._reel_channel_id_from_meta`, `_rr.REELS_BASE`.
- Produces MCP tools (available to master key and `chk_*` channel keys; blocked for `agt_*` since they are NOT added to `_allowed_scoped_tools`):
  - `draft_social_post(reel_id, text, platform="youtube", cover_file=None, scheduled_for=None)`
  - `draft_social_comment(reel_id, text, platform="youtube")`
  - `update_social_item(reel_id, item_id, text=None, cover_file=None, scheduled_for=None)`
  - `list_social_items(reel_id, kind=None, platform=None, status=None)`
  - `approve_social_item(reel_id, item_id)`
  - `send_social_item(reel_id, item_id, dry_run=False)`
  - `cancel_social_item(reel_id, item_id)`
  - `post_youtube_comment(reel_id, item_id, dry_run=False)` — strict alias of `send_social_item` requiring an already-approved YouTube comment `item_id` (raises `ITEM_NOT_YOUTUBE_COMMENT` if `kind != "comment"` or `platform != "youtube"`, never auto-approves).

- [ ] **Step 1: Write failing MCP & capabilities tests in `tests/test_social_posts.py`**

- `test_mcp_social_tools_registered_and_capabilities_updated`: verify all 8 tool names in `reels_mcp.MCP_TOOLS_SPEC`, `reels_capabilities.STUDIO_VERSION == "4.13"`, and `SERVER_CAPABILITIES["social_posts"]["policy"] == "youtube_api_only_no_browser_fallback"`.
- `test_mcp_post_youtube_comment_requires_approved_item`: calling `post_youtube_comment(reel_id, draft_item_id)` raises `ITEM_NOT_APPROVED`; calling on a teaser item raises `ITEM_NOT_YOUTUBE_COMMENT`.
- `test_mcp_channel_isolation_and_agent_key_blocked`: `agent_role="muse"` raises `ROLE_FORBIDDEN` for `draft_social_comment`/`approve_social_item`/`post_youtube_comment`; `scoped_channel_id="taaraf"` raises `CHANNEL_FORBIDDEN` on a `doodle_twist` reel.

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv/bin/pytest tests/test_social_posts.py -k "mcp_" -v`
Expected: FAIL (tools missing / version still `"4.12"`)

- [ ] **Step 3: Edit `reels_mcp.py` and `reels_capabilities.py`**

- Add the 8 tool definitions to `MCP_TOOLS_SPEC`.
- Add dispatch handlers in `_dispatch_mcp_tool` checking `scoped_channel_id` against the reel's `channel_id` (`CHANNEL_FORBIDDEN`) and deriving `actor = agent_role or (f"channel:{scoped_channel_id}" if scoped_channel_id else "mohamed")`.
- Do NOT add any of these 8 tools to `_allowed_scoped_tools` (keeping `agt_*` blocked).
- Update `STUDIO_VERSION = "4.13"` and add `social_posts` dict to `SERVER_CAPABILITIES` (plus a `4.13` changelog entry if `changelog` list is present right below line 264).

- [ ] **Step 4: Run tests to verify pass**

Run: `.venv/bin/pytest tests/test_social_posts.py tests/test_agent_tasks.py tests/test_editor_attribution.py tests/test_visual_polish_and_docs.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add reels_mcp.py reels_capabilities.py tests/test_social_posts.py
git commit -m "feat: expose YouTube social_posts MCP tools and bump capabilities to 4.13"
```

---

### Task 5: Service restart, live smoke check & coder-inbox reply

**Files:**
- Modify: none (runtime deploy + verification + inbox reply)

- [ ] **Step 1: Run full relevant test suite**

Run: `.venv/bin/pytest tests/test_social_posts.py tests/test_multi_channel.py tests/test_cleanup_and_reset.py tests/test_reel_lock.py tests/test_agent_tasks.py -v`
Expected: PASS (0 failures)

- [ ] **Step 2: Restart `reels-studio.service` and confirm live capabilities**

Run: `systemctl --user restart reels-studio.service && sleep 2 && systemctl --user is-active reels-studio.service`
Then verify `GET http://127.0.0.1:8000/reels/api/capabilities` reports `"version": "4.13"`, `"social_posts"` block present, and `social_posts` tools listed in `/reels/mcp`.

- [ ] **Step 3: Reply to `muse` in coder inbox thread `ci_81acc9390f82`**

Post a concise reply via `POST http://127.0.0.1:8000/reels/api/coder-inbox/ci_81acc9390f82/reply` summarizing:
- Shipped commit SHA(s), capabilities `4.13`, and 8 new MCP tools + 6 REST routes.
- Scope confirmed: **YouTube-only, API-only (zero browser/CDP fallback)**.
- Reminder that both `taaraf` and `doodle_twist` need a one-time YouTube OAuth re-authorization in Settings (or `python3 youtube_upload.py --channel <cid> --auth`) to grant `https://www.googleapis.com/auth/youtube.force-ssl` before live comment posting.
- Ready for `muse` to verify draft/approve/dry-run/error codes live (and live comment send once re-authorized and Mohamed approves a reel).
