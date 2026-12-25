# Safe `reels-studio.service` Restart Button Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a master-key-only Restart Reels Studio button in the Settings web UI that safely restarts `reels-studio.service` via graceful `SIGTERM` (leveraging systemd `Restart=always`), warns before interrupting active jobs, and confirms the new process booted via `/health`.

**Architecture:** `server.py` exposes a process-local `BOOT_ID` / `STARTED_AT` on `GET /health` and blocks `/reels/api/service/` for all scoped channel and agent keys. `reels_routes.py` adds `POST /reels/api/service/restart` with defense-in-depth master-key verification, an active-job check against `job_queue.queue.snapshot()`, duplicate-trigger protection, and a delayed `os.kill(os.getpid(), signal.SIGTERM)` on a daemon thread. `templates/settings.html` adds a **Service Control** card that reuses `App.confirm`, handles the `409 ACTIVE_JOBS` force-confirm flow, and polls `/health` until `boot_id` changes.

**Tech Stack:** Python 3, FastAPI, pytest / `fastapi.testclient`, vanilla JS (`App.apiFetch`, `App.confirm`, `App.toast`) in Jinja/static HTML template.

**Spec:** [docs/superpowers/specs/2026-12-25-service-restart-design.md](../specs/2026-12-25-service-restart-design.md)

## Global Constraints
- Only `reels-studio.service` is restarted (no companion services).
- Zero shell or `systemctl` subprocesses; restart uses `os.kill(os.getpid(), signal.SIGTERM)` on a `0.5s` delayed daemon thread.
- Strictly master API key (`REELS_API_KEY`) only: reject scoped `chk_...` keys (`403 CHANNEL_FORBIDDEN`), per-agent keys (`403 ROLE_FORBIDDEN`), and media session cookies (`401`). Route also enforces `agent_role == "mohamed"` and `scoped_channel_id is None` (`403 MASTER_KEY_REQUIRED`).
- Preserve existing unrelated uncommitted changes in the working tree; stage only files touched by each task when committing.

## Review Focus
- Scoped `chk_...` key calling `POST /reels/api/service/restart` must receive `403 CHANNEL_FORBIDDEN` and never schedule a restart.
- Scoped per-agent key (`muse` / `instinct` / `gemini`) calling `POST /reels/api/service/restart` must receive `403 ROLE_FORBIDDEN` and never schedule a restart.
- Master-key request when `job_queue` has `running` jobs and `force` is false/omitted must return `409 ACTIVE_JOBS` with `running_jobs` and not schedule a restart; passing `force: true` must return `202` and schedule it.
- Duplicate concurrent `POST /reels/api/service/restart` while a restart is already scheduled must return `409 RESTART_IN_PROGRESS` instead of spawning a second `SIGTERM` timer.
- Malformed or empty request body on `POST /reels/api/service/restart` must be treated as `{ "force": false }` rather than raising a 500 or 422.

---

### Task 1: Boot Identity, Middleware Guard, and Restart Endpoint

**Files:**
- Modify: `server.py:55-65` (add `BOOT_ID`, `STARTED_AT`), `server.py:130-150` (block `/reels/api/service/` for scoped channel keys), `server.py:278-295` (include `boot_id` and `started_at` in `GET /health`)
- Modify: `reels_routes.py:2162-2172` (add `POST /reels/api/service/restart` and `_restart_state` helper right after queue routes)
- Test: `tests/test_service_restart.py`

**Interfaces:**
- Consumes: `job_queue.queue.snapshot() -> {"active_count": int, "running": list[dict], "queued": list[dict], "recent": list[dict]}`
- Produces:
  - `GET /health` response includes `"boot_id": str` (UUID4 hex) and `"started_at": str` (ISO-8601 UTC timestamp).
  - `POST /reels/api/service/restart` accepts optional JSON body `{"force": bool}` (default `False`).
    - `401` if unauthenticated or media-session cookie only.
    - `403` `CHANNEL_FORBIDDEN` for `chk_...` keys (middleware).
    - `403` `ROLE_FORBIDDEN` for per-agent keys (middleware).
    - `403` `MASTER_KEY_REQUIRED` if `request.state.agent_role != "mohamed"` or `request.state.scoped_channel_id is not None` (route defense in depth).
    - `409` `ACTIVE_JOBS` with `{"error": str, "error_code": "ACTIVE_JOBS", "running_jobs": list[dict], "queued_count": int}` when running jobs exist and `force` is false.
    - `409` `RESTART_IN_PROGRESS` with `{"error": str, "error_code": "RESTART_IN_PROGRESS"}` when a restart timer is already scheduled.
    - `202` with `{"status": "restarting", "boot_id": str, "started_at": str, "delay_seconds": 0.5}` and schedules `os.kill(os.getpid(), signal.SIGTERM)` on a daemon thread after `0.5` seconds.

- [ ] **Step 1: Write failing tests in `tests/test_service_restart.py`**

Create `tests/test_service_restart.py` using `fastapi.testclient.TestClient(server.app)` (setting `REELS_API_KEY` to a test key >= 24 chars if not already set in env before importing `server`, or reading `server.API_KEY`). Monkeypatch `reels_routes._schedule_self_sigterm` (or `os.kill`) and `reels_routes._reset_restart_flag` in a fixture so tests never kill the test runner. Assert:
- `test_health_includes_boot_id_and_started_at`: `GET /health` returns 200 with non-empty `boot_id` and `started_at` matching `server.BOOT_ID` / `server.STARTED_AT`.
- `test_restart_requires_auth`: `POST /reels/api/service/restart` with no key returns `401`.
- `test_restart_rejects_channel_scoped_key`: mock `channels.resolve_channel_from_key` returning `"ch2"`, send `chk_ch2_test`, assert `403` and `error_code == "CHANNEL_FORBIDDEN"`, restart scheduler not called.
- `test_restart_rejects_agent_scoped_key`: mock `agent_tasks.resolve_key_info` returning `{"role": "muse", "channel_id": None}`, assert `403` and `error_code == "ROLE_FORBIDDEN"`, restart scheduler not called.
- `test_restart_blocks_when_running_jobs_exist`: mock `job_queue.queue.snapshot()` returning 1 running job and 2 queued jobs, send master key with empty body, assert `409`, `error_code == "ACTIVE_JOBS"`, `len(running_jobs) == 1`, `queued_count == 2`, restart scheduler not called.
- `test_restart_force_overrides_active_jobs`: same mock with `{"force": true}`, assert `202`, `status == "restarting"`, `boot_id == server.BOOT_ID`, `delay_seconds == 0.5`, restart scheduler called once.
- `test_restart_handles_malformed_body_as_no_force`: send invalid JSON with running jobs, assert `409 ACTIVE_JOBS` (not 500/422).
- `test_restart_rejects_duplicate_in_progress`: call once with no running jobs (`202`), call again (`409`, `error_code == "RESTART_IN_PROGRESS"`), restart scheduler called only once total.
- `test_restart_defense_in_depth_checks_request_state`: call `api_restart_service` directly with a fake request whose `state.agent_role == "gemini"` and `state.scoped_channel_id = "ch1"`, assert `403` and `error_code == "MASTER_KEY_REQUIRED"`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_service_restart.py -v`
Expected: FAIL (`BOOT_ID` missing / `404` on `/reels/api/service/restart`).

- [ ] **Step 3: Implement `BOOT_ID` / `STARTED_AT` and middleware guard in `server.py`**

- Import `uuid` and `from datetime import datetime, timezone`.
- Define module-level `BOOT_ID = uuid.uuid4().hex` and `STARTED_AT = datetime.now(timezone.utc).isoformat()`.
- In the `chk_` scoped-channel middleware block, add `or path.startswith("/reels/api/service/")` to the forbidden paths check.
- In `health()`, include `"boot_id": BOOT_ID` and `"started_at": STARTED_AT`.
- Note: the per-agent middleware block already uses an allowlist, so `/reels/api/service/` is automatically rejected with `403 ROLE_FORBIDDEN`.

- [ ] **Step 4: Implement `POST /reels/api/service/restart` in `reels_routes.py`**

- Add `import signal` (if not already imported).
- Add module-level `_restart_lock = threading.Lock()`, `_restart_scheduled = False`, and `RESTART_DELAY_SECONDS = 0.5`.
- Add helper `_schedule_self_sigterm(delay_seconds: float = RESTART_DELAY_SECONDS) -> None` that starts a daemon `threading.Thread` sleeping `delay_seconds` then calling `os.kill(os.getpid(), signal.SIGTERM)`.
- Add helper `_get_boot_info() -> Dict[str, str]` returning `{"boot_id": ..., "started_at": ...}` read from `sys.modules.get("server")` (falling back to empty strings if imported standalone in tests).
- Add `@router.post("/reels/api/service/restart")` `async def api_restart_service(request: Request)` implementing the exact contract in **Interfaces**. Note: check `request.state.agent_role` and `request.state.scoped_channel_id` before inspecting `job_queue` or `_restart_scheduled`. Summarize each running job in `running_jobs` with `id`, `type`, `reel_id`, `status`, and `message`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_service_restart.py -v`
Expected: All tests PASS.

- [ ] **Step 6: Commit Task 1**

```bash
git add server.py reels_routes.py tests/test_service_restart.py
git commit -m "feat: add master-key-only reels-studio restart endpoint"
```

---

### Task 2: Service Control Card in Settings Web UI

**Files:**
- Modify: `templates/settings.html` (add `#serviceControlCard` section after `#pushSettingsCard` and JS wiring before the closing IIFE)
- Test: `tests/test_service_restart.py` (add lightweight HTML smoke test verifying card, button, and endpoint string exist in `settings.html`)

**Interfaces:**
- Consumes: `GET /health` (`boot_id`, `started_at`), `POST /reels/api/service/restart` (`202` / `403` / `409 ACTIVE_JOBS` / `409 RESTART_IN_PROGRESS`), `App.apiFetch`, `App.confirm(message, label)`, `App.toast(message, kind)`.
- Produces: `#serviceControlCard`, `#restartServiceBtn`, `#serviceStatusText` in `templates/settings.html`.

- [ ] **Step 1: Add UI smoke test to `tests/test_service_restart.py`**

Add `test_settings_html_contains_service_control_card` reading `templates/settings.html` and asserting presence of `id="serviceControlCard"`, `id="restartServiceBtn"`, `id="serviceStatusText"`, and `/reels/api/service/restart`.

- [ ] **Step 2: Run the new test to verify it fails**

Run: `.venv/bin/pytest tests/test_service_restart.py::test_settings_html_contains_service_control_card -v`
Expected: FAIL.

- [ ] **Step 3: Add Service Control card and restart handler in `templates/settings.html`**

- After `#pushSettingsCard`, add a `<section class="card ch-card" id="serviceControlCard">` matching existing card styling:
  - Heading: `Service Control`
  - Subtitle (`#serviceStatusText`): `Restart reels-studio.service safely. Requires the master API key.`
  - Button: `<button class="btn btn--danger" type="button" id="restartServiceBtn">Restart Reels Studio</button>`
- In the inline `<script>`, implement `requestServiceRestart()`:
  - Check `App.getKey()`; if missing, open login (`App.openLogin && App.openLogin()`) or toast error.
  - First call `App.confirm("Restart reels-studio.service? The studio will be briefly unavailable for a few seconds.", "Restart")` (return if cancelled).
  - `POST /reels/api/service/restart` with `{"force": false}` via `App.apiFetch`.
  - If `403`: update `#serviceStatusText` to explain that only the master API key can restart the service and toast `"Master API key required"`.
  - If `409` with `error_code === "ACTIVE_JOBS"`: build a concise summary of `running_jobs` (count + types/reel IDs) and prompt `App.confirm(..., "Force restart")`. If confirmed, re-send `POST /reels/api/service/restart` with `{"force": true}`.
  - If `409` with `error_code === "RESTART_IN_PROGRESS"`: show status `"A restart is already in progress…"`.
  - If `202`: disable `#restartServiceBtn`, capture `oldBootId = data.boot_id`, set `#serviceStatusText` to `"Restarting reels-studio.service…"`, and poll `fetch("/health", { cache: "no-store" })` every `1000ms` for up to `30s`.
    - When `/health` returns `200` with `health.boot_id && health.boot_id !== oldBootId`: re-enable button, update `#serviceStatusText` with `"Service restarted and online."`, and `App.toast("Reels Studio restarted", "ok")`.
    - On timeout: re-enable button, set `#serviceStatusText` to `"Restart timed out — check service status."`, and `App.toast("Restart timed out", "error")`.
  - Wire click listener on `#restartServiceBtn`.

- [ ] **Step 4: Run tests and verify**

Run: `.venv/bin/pytest tests/test_service_restart.py -v`
Expected: All tests PASS.

- [ ] **Step 5: Commit Task 2**

```bash
git add templates/settings.html tests/test_service_restart.py
git commit -m "feat: add service restart control card to settings UI"
```
