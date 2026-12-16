# Web Push Notifications Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enable native Web Push notifications (VAPID + Service Worker + PWA manifest) in Taaraf Studio so the operator is notified on desktop and mobile whenever a new reel is created or a new job enters the queue.

**Architecture:** Add a self-contained `web_push.py` module using `pywebpush` for VAPID key generation/persistence (`data/push_config.json`, `0600`), subscription storage (`data/push_subscriptions.json`, `0600`), and non-blocking background push delivery with `404`/`410` auto-pruning. Hook `DualLaneQueue.enqueue` (and completion/failure) plus both reel-creation paths (`reels_routes.api_create_reel` and `reels_mcp._mcp_create_reel`), expose `/reels/api/push/*` management endpoints plus `/reels/sw.js` and `/reels/manifest.webmanifest`, and add UI controls in `shell.html`, `app.js`, and `settings.html`.

**Tech Stack:** FastAPI, `pywebpush`, `cryptography`, Service Worker API, Push API, Web App Manifest, vanilla JS.

**Spec:** `docs/superpowers/specs/2026-12-16-web-push-notifications-design.md`

## Global Constraints
- Persist push config and subscriptions in `data/` with atomic writes (`tmp` + `os.replace`) and `0600` permissions.
- All `/reels/api/push/*` endpoints are API-key protected (via existing `server.py` middleware).
- `/reels/sw.js` and `/reels/manifest.webmanifest` are unauthenticated `GET` routes registered **before** `@router.get("/reels/{reel_id}")`.
- Push dispatch MUST NEVER block HTTP requests, MCP calls, or queue workers, and MUST swallow/log delivery errors cleanly.
- Do not break existing asset query strings checked by `tests/test_studio_ui_redesign.py`.

## Review Focus
- Malformed or missing `endpoint`/`keys` (`p256dh`, `auth`) in `POST /reels/api/push/subscribe` returns HTTP `400` without crashing or corrupting storage.
- Stale push subscriptions returning HTTP `404` or `410` from the push service are automatically pruned from `data/push_subscriptions.json`.
- Updating an existing reel (where `rdir` already exists) or deduplicating an active job (`deduplicated=True`) MUST NOT trigger a push notification.
- Push dispatch when `subscriptions` is empty or when an event type is disabled is a fast no-op without calling `pywebpush.webpush`.
- Service Worker serves with `Content-Type: application/javascript`, `Cache-Control: no-cache`, and `Service-Worker-Allowed: /`.

---

### Task 1: Install `pywebpush` and Build `web_push.py`

**Files:**
- Create: `web_push.py`
- Test: `tests/test_web_push.py`

**Interfaces:**
- Produces:
  - `WebPushManager(config_path, subs_path, sender=None)`
  - `manager.get_status() -> dict` (`enabled`, `vapid_public_key`, `subscription_count`, `events`)
  - `manager.subscribe(sub: dict, user_agent: str = "") -> dict`
  - `manager.unsubscribe(endpoint: str) -> dict`
  - `manager.update_events(events: dict) -> dict`
  - `manager.notify_event(event_type: str, title: str, body: str, url: str = "/reels", tag: str = "") -> None` (non-blocking background dispatch)
  - `manager.send_test(endpoint: Optional[str] = None) -> dict` (synchronous summary: `{sent, failed, pruned, total}`)
  - Module singleton `push_manager = WebPushManager()`

- [ ] **Step 1: Install `pywebpush` in `.venv`**
  Run: `.venv/bin/pip install pywebpush`
- [ ] **Step 2: Write failing unit tests in `tests/test_web_push.py`**
  Cover VAPID key auto-generation & persistence (`0600`), subscribe validation (`400`/ValueError on bad payload), subscribe/unsubscribe CRUD, event filtering, `404`/`410` auto-pruning, and non-blocking `notify_event`.
- [ ] **Step 3: Implement `web_push.py`**
  Use `py_vapid.Vapid02` (or `cryptography` EC P-256) to generate URL-safe base64 uncompressed public key (65 bytes) + PEM private key stored in `data/push_config.json` (`0600`), and `pywebpush.webpush` for sending.
- [ ] **Step 4: Run `pytest tests/test_web_push.py -v`**

---

### Task 2: Wire Queue Hooks, Reel Creation Hooks, and FastAPI Routes

**Files:**
- Modify: `job_queue.py` (add `add_listener` / hook calls on non-deduplicated enqueue and job done/error)
- Modify: `reels_routes.py` (register queue listener, hook `api_create_reel` for brand-new reels, add `/reels/sw.js`, `/reels/manifest.webmanifest`, `_render_page` manifest link injection, and `/reels/api/push/*` endpoints)
- Modify: `reels_mcp.py` (hook `_mcp_create_reel` for brand-new reels)
- Test: `tests/test_web_push.py` (add route, queue-hook, and reel-creation hook tests)

- [ ] **Step 1: Add listener hooks to `DualLaneQueue` in `job_queue.py`**
  Fire `job_queued` only when `deduplicated=False`; fire `job_finished` / `job_failed` on terminal states.
- [ ] **Step 2: Hook brand-new reel creation in `reels_routes.py` and `reels_mcp.py`**
  Capture `is_new = not os.path.isdir(rdir)` before `os.makedirs(rdir, exist_ok=True)` and call `web_push.notify_reel_created(...)` after saving metadata.
- [ ] **Step 3: Add `/reels/sw.js`, `/reels/manifest.webmanifest`, manifest `<link>` injection, and `/reels/api/push/*` endpoints in `reels_routes.py`**
- [ ] **Step 4: Run `pytest tests/test_web_push.py tests/test_studio_ui_redesign.py -v`**

---

### Task 3: Add Service Worker, Icons, and Web UI Controls

**Files:**
- Create: `templates/ui/sw.js`
- Modify: `templates/ui/icons.svg` (add `i-bell` icon if missing)
- Modify: `templates/ui/shell.html` (add push toggle button in `.rail-foot`)
- Modify: `templates/ui/app.js` (register SW, manage subscription state, toggle handler, expose `App.push`)
- Modify: `templates/ui/app.css` (style push dot/active state if needed)
- Modify: `templates/settings.html` (add Push Notifications card with status, event toggles, and Test button)

- [ ] **Step 1: Create `templates/ui/sw.js`**
  Handle `push` (parse JSON `{title, body, url, tag, icon}`, call `self.registration.showNotification`) and `notificationclick` (focus existing studio window or open `url`).
- [ ] **Step 2: Add bell icon & rail button in `icons.svg` and `shell.html`, and push controller in `app.js`**
- [ ] **Step 3: Add Push Notifications card to `settings.html`**
- [ ] **Step 4: Run full pytest suite to verify zero regressions**

---

### Task 4: Verify Live Server Restart & Push

- [ ] **Step 1: Restart `reels-studio.service` via `systemctl --user restart reels-studio.service`**
- [ ] **Step 2: Smoke-test live endpoints (`/health`, `/reels/sw.js`, `/reels/manifest.webmanifest`, `/reels/api/push/status`)**
- [ ] **Step 3: Commit all changes cleanly and `git push`**
