# Web Push Notifications for Taaraf Studio — Design

**Date:** 2026-12-16
**Size:** Small change

## Intent & Why
Notify the studio operator on desktop and mobile (even when the browser tab is closed) whenever AI agents or API clients create a new reel or enqueue a background job.

## Goals, Non-Goals & Anti-Goals
- **Goals:**
  - Deliver native browser push notifications when:
    1. A genuinely **new reel** is created (`POST /reels/api/create` or MCP `create_reel` when the reel directory does not yet exist).
    2. A genuinely **new job** enters the queue (`DualLaneQueue.enqueue` when `deduplicated=False`).
  - Support desktop browsers and mobile (Android Chrome; iOS Safari via "Add to Home Screen" PWA manifest).
  - Clicking a notification focuses or opens `/reels/<reel_id>` (or `/reels/queue` if no `reel_id`).
  - Provide a quick subscribe/unsubscribe toggle in the shared sidebar rail (`shell.html`) and a **Push Notifications** card in `settings.html` (status, subscribed device count, event toggles, and a test-push button).
- **Non-Goals:**
  - Third-party notification bridges (Telegram/ntfy/email).
  - Per-user multi-tenant accounts (studio uses a single API key).
  - Firing notifications on metadata updates to existing reels or deduplicated job re-submissions.
- **Anti-Goals:**
  - Blocking HTTP/MCP requests or queue workers when a push service is slow or unreachable (dispatch must be async/background with short timeouts, and stale `404`/`410` subscriptions must be auto-pruned).
  - Leaking VAPID private keys or subscription endpoints/keys without `0600` file permissions or API-key auth.

## Constraints
- Server runs FastAPI + Uvicorn behind HTTPS (`REELS_PUBLIC_BASE_URL=https://co.undo.it`).
- `/reels/api/*` requires `X-Api-Key` (`server.py` middleware); `/reels/*` HTML and UI assets are unauthenticated `GET`.
- Service Worker and Web App Manifest must be served with appropriate MIME types and `Cache-Control: no-cache` (for `sw.js`).
- Single-process FastAPI server with JSON persistence in `data/` (`0600` permissions, atomic write via temp file + `os.replace`).

## Approaches Considered
1. **Native Web Push via `pywebpush` + Service Worker + PWA Manifest (Selected)**
   - Installs `pywebpush` in `.venv`. Auto-generates VAPID keypair (`data/push_config.json`, `0600`) and stores subscriptions (`data/push_subscriptions.json`, `0600`).
   - *Trade-off:* Adds one small Python dependency in exchange for reliable RFC 8291/8292 encryption and VAPID JWT signing across Chrome, Firefox, and Safari/Apple Push.
2. **Hand-rolled Web Push on `cryptography`**
   - Zero new pip packages, but maintaining custom ECDH/HKDF/AES-128-GCM + VAPID signing is brittle across browser push services.
3. **Tab-only `Notification` API via existing queue polling (Rejected)**
   - Fails the core requirement: does not work when the browser tab is closed or on mobile.

## Architecture & Key Decisions
- **Backend module (`web_push.py`):**
  - Lazily generates/loads VAPID public/private keys (EC P-256) and notification event preferences (`job_queued: true`, `reel_created: true`, `job_finished: false`, `job_failed: false`) in `data/push_config.json` (`0600`).
  - Stores PushSubscription records in `data/push_subscriptions.json` (`0600`), keyed by `endpoint`, with `created_at` and optional `user_agent` label.
  - Exposes `notify_event(event_type, title, body, url, tag)` which checks event preferences and dispatches to all subscribed endpoints in background threads (`asyncio.to_thread` / `ThreadPoolExecutor`) so callers never block. Auto-removes subscriptions returning HTTP `404` or `410`.
- **Event hooks:**
  - `job_queue.py`: optional `on_enqueue` / `on_finish` listener callbacks registered by `reels_routes.py` (or direct hook in `DualLaneQueue`), firing `job_queued` only when `deduplicated=False`.
  - `reels_routes.py` (`api_create_reel`) & `reels_mcp.py` (`_mcp_create_reel`): detect `is_new = not os.path.isdir(rdir)` before `os.makedirs`, and fire `reel_created` after metadata is saved.
- **API routes (`reels_routes.py`, API-key protected):**
  - `GET /reels/api/push/status` — returns `{enabled, vapid_public_key, subscription_count, events}`.
  - `POST /reels/api/push/subscribe` — saves/updates a browser `PushSubscription`.
  - `POST /reels/api/push/unsubscribe` — removes a `PushSubscription` by `endpoint`.
  - `POST /reels/api/push/settings` — updates enabled event flags.
  - `POST /reels/api/push/test` — sends a test push to all (or the caller's) subscribed endpoints and returns delivery summary.
- **PWA / Service Worker assets (unauthenticated `GET` under `/reels/`):**
  - `GET /reels/sw.js` — Service Worker (`Content-Type: application/javascript`, `Cache-Control: no-cache`, `Service-Worker-Allowed: /`) handling `push` and `notificationclick`.
  - `GET /reels/manifest.webmanifest` — PWA manifest (`name: "Taaraf Studio"`, `display: "standalone"`, `start_url: "/reels"`, icon).
  - `_render_page()` injects `<link rel="manifest" href="/reels/manifest.webmanifest">` into `<head>` for all studio HTML pages.
- **Frontend (`shell.html`, `app.js`, `settings.html`, `icons.svg`):**
  - Sidebar rail footer button (bell icon + active dot) to toggle push notifications on the current browser with one click.
  - `settings.html` Push Notifications card: permission/subscription status, iOS Add-to-Home-Screen hint when applicable, event checkboxes (`New reel created`, `Job enters queue`, plus optional `Job finished` / `Job failed`), and `Send test notification` button.

## Left to the Builder
- Exact copy/wording for notification titles and bodies (include reel title/slug, editor name if available, and job type/lane).
- Icon SVG/PNG sizing for the PWA manifest and notification badge.
- Unit tests mocking `pywebpush.webpush` to verify key generation, subscription CRUD, `410` pruning, event filtering, and hook firing on new vs existing reels and new vs deduplicated jobs.
