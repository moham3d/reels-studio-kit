# Safe `reels-studio.service` Restart Button — Design

## Intent & Why
Allow restarting `reels-studio.service` directly from the Reels Studio web UI without SSH/CLI access, while preventing unauthorized triggers and accidental interruption of active background jobs.

## Goals
- Provide a **Restart Reels Studio** button in the web UI (`templates/settings.html`).
- Restrict the restart API strictly to the **master API key** (`REELS_API_KEY`).
- Warn before interrupting active jobs in `job_queue` (`render`, `flow`, `publish`, `gpu`).
- Confirm the server genuinely restarted (new process boot ID / `started_at`) rather than falsely succeeding against the exiting process.

## Non-Goals
- Restarting companion services (`blender-mcp.service`, `chrome-vnc.service`, `lan-video-server.service`).
- Drain mode (blocking new jobs and waiting for running jobs to finish).
- Remote restart via MCP tools or scoped agent/channel keys.

## Anti-Goals
- Executing `systemctl` or any shell subprocess from a web request.
- Allowing scoped `chk_...` channel keys, per-agent keys (`muse`/`instinct`/`gemini`), or media session cookies to trigger a restart.

## Constraints
- `reels-studio.service` runs under `systemctl --user` with `Restart=always` and `RestartSec=3`.
- FastAPI middleware in `server.py` enforces authentication and sets `request.state.agent_role`.
- `templates/ui/shell.html` already provides `#confirmDialog` and toast notifications via `templates/ui/app.js`.

## Approaches Considered
1. **Graceful `SIGTERM` + systemd `Restart=always` (Selected):** Endpoint responds `202 Accepted` with the current boot ID, then schedules `os.kill(os.getpid(), signal.SIGTERM)` on a short delay (~0.5s). Zero subprocesses or D-Bus dependencies. Relies on systemd's existing `Restart=always` policy.
2. **Detached `systemctl --user restart reels-studio.service`:** Works even without `Restart=always`, but requires D-Bus/`XDG_RUNTIME_DIR` in the runtime environment and adds subprocess plumbing.
3. **Drain mode before restart:** Safest for unattended restarts, but requires invasive changes to `job_queue.py` enqueue/lifecycle logic.

## Decided Design
- **Boot identity (`server.py`):** Record a process-local `BOOT_ID` (UUID) and `STARTED_AT` (ISO UTC timestamp) at module load. Expose both on `GET /health`.
- **Auth guard (`server.py` + `reels_routes.py`):**
  - Block `/reels/api/service/` for scoped `chk_...` channel keys (`403 CHANNEL_FORBIDDEN`) and per-agent keys (`403 ROLE_FORBIDDEN`).
  - Inside the endpoint itself, verify `getattr(request.state, "agent_role", None) == "mohamed"` and `getattr(request.state, "scoped_channel_id", None) is None` as defense in depth (`403 MASTER_KEY_REQUIRED`).
- **Endpoint (`POST /reels/api/service/restart`):**
  - Accept optional JSON body `{ "force": bool }` (default `false`).
  - Guard against duplicate concurrent restart triggers with a module-level lock/flag.
  - Inspect `job_queue.queue.snapshot()` for currently running jobs (and optionally queued count for context).
  - If running jobs exist and `force` is false, return `409 Conflict` with `{ "error": "...", "error_code": "ACTIVE_JOBS", "running_jobs": [...] }`.
  - Otherwise return `202 Accepted` with `{ "status": "restarting", "boot_id": ..., "started_at": ..., "delay_seconds": 0.5 }` and schedule `os.kill(os.getpid(), signal.SIGTERM)` after `0.5s` on a daemon thread.
- **UI (`templates/settings.html`):**
  - Add a **Service Control** card with a **Restart Reels Studio** button and status text.
  - Clicking opens `#confirmDialog`. If the API returns `409 ACTIVE_JOBS`, display the running job summary in `#confirmDialog` and offer a second confirmation to force restart (`{ "force": true }`).
  - After `202 Accepted`, disable the button, show a "Restarting…" status, and poll `GET /health` until `boot_id` changes (with a reasonable timeout, e.g. 30s). On success, re-enable and show a toast; on timeout, show a clear retry/error message.
  - Show a clear inline note if the browser receives `403` (scoped key in use).

## Left to the Builder
- Exact polling interval (e.g. 1s) and timeout (e.g. 30s) in `settings.html`.
- Exact wording and CSS styling matching existing `.card` / `.ch-card` classes in `settings.html`.
- Unit tests covering master-key-only auth, `409 ACTIVE_JOBS` vs `force: true`, duplicate restart protection, and `BOOT_ID` in `/health`.
