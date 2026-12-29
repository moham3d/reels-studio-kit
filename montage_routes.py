"""Separate REST API and HTML page router for the /montage raw-takes lane.

Strictly isolated from /reels, data/reels/, data/channels.json, and publishing.
There is intentionally NO publish route anywhere under /montage.
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import re
import tempfile
from typing import Any, List, Optional
from urllib.parse import unquote

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

import agent_tasks
import job_queue
import montage_analysis
import montage_edl
import montage_render
import montage_store

router = APIRouter()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.join(BASE_DIR, "templates")
UI_DIR = os.path.join(TEMPLATE_DIR, "ui")
_CHUNK_BYTES = 1024 * 1024


def _default_max_upload_mb() -> int:
    raw = (os.environ.get("MONTAGE_MAX_UPLOAD_MB") or "").strip()
    if raw:
        return max(1, int(raw))
    reels_raw = (os.environ.get("REELS_MAX_UPLOAD_MB") or "").strip()
    if reels_raw:
        return max(2048, int(reels_raw))
    return 2048


MONTAGE_MAX_UPLOAD_MB: int | float = _default_max_upload_mb()


def _max_upload_bytes() -> int:
    return int(float(MONTAGE_MAX_UPLOAD_MB) * 1024 * 1024)
_EXTRA_MIME_TYPES = {
    ".srt": "text/plain; charset=utf-8",
    ".vtt": "text/vtt; charset=utf-8",
    ".ass": "text/plain; charset=utf-8",
    ".json": "application/json",
}
_SAFE_HEADER_NAME_RE = re.compile(r'["\r\n\\]')


def _get_storage() -> montage_store.MontageStorage:
    return montage_store.LocalMontageStorage(montage_store.DEFAULT_MONTAGE_ROOT)


def _error(message: str, error_code: str, status_code: int, **extra: Any) -> JSONResponse:
    payload: dict[str, Any] = {"error": message, "error_code": error_code}
    payload.update(extra)
    return JSONResponse(payload, status_code=status_code)


def _read_text_safe(path: str) -> str:
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return ""
    return ""


def _render_montage_page() -> HTMLResponse:
    page = _read_text_safe(os.path.join(TEMPLATE_DIR, "montage.html"))
    if not page:
        page = (
            "<!doctype html>"
            "<html lang='en'><head><meta charset='utf-8'>"
            "<title>Montage Studio</title></head>"
            "<body><h1>Montage Studio</h1>"
            "<p>UI template pending (Task 6).</p></body></html>"
        )
    shell = _read_text_safe(os.path.join(UI_DIR, "shell.html"))
    html_body = page.replace("<!-- @shell -->", shell)
    return HTMLResponse(html_body, status_code=200, headers={"Cache-Control": "no-cache"})


async def _read_optional_json_object(request: Request) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    raw = await request.body()
    if not raw or not raw.strip():
        return {}, None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, _error("Request body must be valid JSON.", "INVALID_JSON", 400)
    if not isinstance(data, dict):
        return None, _error("Request body must be a JSON object.", "INVALID_PAYLOAD", 422)
    return data, None


def _has_valid_proxy_approval(job: dict[str, Any]) -> bool:
    edl_rev = job.get("edl_revision") or 0
    approved_rev = job.get("approved_edl_revision")
    return (
        not isinstance(approved_rev, bool)
        and isinstance(approved_rev, int)
        and not isinstance(edl_rev, bool)
        and isinstance(edl_rev, int)
        and edl_rev >= 1
        and approved_rev == edl_rev
    )


def _load_job_or_error(
    job_id: str,
    store: montage_store.MontageStorage,
    request: Request | None = None,
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    try:
        job = montage_store.load_job(job_id, storage=store)
    except ValueError as exc:
        return None, _error(str(exc), str(exc), 400)
    except FileNotFoundError:
        return None, _error(f"Montage job '{job_id}' not found.", "MONTAGE_JOB_NOT_FOUND", 404)
    if request is not None:
        scoped_cid = getattr(request.state, "scoped_channel_id", None)
        if scoped_cid:
            job_cid = str(job.get("channel_id") or "").strip().lower()
            if job_cid != str(scoped_cid).strip().lower():
                return None, _error(
                    f"Scoped '{scoped_cid}' key may not access montage job '{job_id}'.",
                    "CHANNEL_FORBIDDEN",
                    403,
                )
    return job, None


def _ref_to_stream_url(job_id: str, ref: Any, store: montage_store.MontageStorage) -> str | None:
    rel_path = ref.get("rel_path") if isinstance(ref, dict) else (ref if isinstance(ref, str) else None)
    if not rel_path or not isinstance(rel_path, str):
        return None
    norm = rel_path.lstrip("/")
    if not norm.startswith(f"{job_id}/"):
        norm = f"{job_id}/{norm}"
    try:
        return store.get_stream_url(norm)
    except ValueError:
        return None


def _serialize_job(job: dict[str, Any], store: montage_store.MontageStorage) -> dict[str, Any]:
    job_id = str(job.get("job_id") or "")
    out = dict(job)
    raw_urls: dict[str, str] = {}
    takes_out: list[dict[str, Any]] = []
    for take in job.get("takes") or []:
        t_copy = dict(take)
        url = _ref_to_stream_url(job_id, take, store)
        if url:
            t_copy["url"] = url
            if take.get("take_id"):
                raw_urls[str(take["take_id"])] = url
        takes_out.append(t_copy)
    out["takes"] = takes_out

    proxy_urls: dict[str, str] = {}
    for key, ref in (job.get("proxy_files") or {}).items():
        url = _ref_to_stream_url(job_id, ref, store)
        if url:
            proxy_urls[str(key)] = url

    final_urls: dict[str, str] = {}
    for key, ref in (job.get("final_files") or {}).items():
        url = _ref_to_stream_url(job_id, ref, store)
        if url:
            final_urls[str(key)] = url

    out["proxy_approved"] = _has_valid_proxy_approval(job)
    out["file_urls"] = {
        "edl": f"/montage/api/jobs/{job_id}/edl",
        "analysis": f"/montage/api/jobs/{job_id}/analysis" if job.get("analysis") else None,
        "review": _ref_to_stream_url(job_id, "output/review.json", store) if job.get("review") else None,
        "raw": raw_urls,
        "proxy": proxy_urls,
        "final": final_urls,
    }
    return out


def _validate_upload_filename(filename: str) -> tuple[str, str]:
    if not isinstance(filename, str) or not filename or "\x00" in filename:
        raise ValueError("INVALID_FILENAME")
    if "/" in filename or "\\" in filename or filename in (".", ".."):
        raise ValueError("INVALID_FILENAME")
    if os.path.basename(filename) != filename:
        raise ValueError("INVALID_FILENAME")
    ext = os.path.splitext(filename)[1].lower()
    if ext not in montage_store.ALLOWED_RAW_EXTS:
        raise ValueError("UNSUPPORTED_RAW_FORMAT")
    return filename, ext


def _actor_role_from_request(request: Request) -> tuple[str | None, JSONResponse | None]:
    raw = str(getattr(request.state, "agent_role", None) or "").strip().lower()
    if not raw or raw.startswith("channel:"):
        return None, _error(
            f"Role '{raw or 'anonymous'}' may not perform this montage action.",
            "ROLE_FORBIDDEN",
            403,
        )
    norm = agent_tasks.normalize_role(raw)
    if norm not in agent_tasks.VALID_ROLES:
        return None, _error(
            f"Role '{raw}' may not perform this montage action.",
            "ROLE_FORBIDDEN",
            403,
        )
    return norm, None


def _raw_files_tail(request: Request) -> str | None:
    raw_bytes = request.scope.get("raw_path")
    if not raw_bytes:
        return None
    raw_text = raw_bytes.decode("latin-1", errors="replace")
    marker = "/files/"
    idx = raw_text.find(marker)
    if idx < 0:
        return None
    return raw_text[idx + len(marker):]


def _check_safe_rel_segments(candidate: str) -> list[str]:
    if not isinstance(candidate, str) or not candidate:
        raise ValueError("INVALID_PATH")
    if "\x00" in candidate or "\\" in candidate:
        raise ValueError("INVALID_PATH")
    stripped = candidate.lstrip()
    if stripped.startswith("/") or candidate != stripped or candidate.strip() != candidate:
        raise ValueError("INVALID_PATH")
    parts = candidate.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("PATH_TRAVERSAL")
    return parts


def _resolve_safe_job_file(
    request: Request,
    job_id: str,
    rel_path: str,
    store: montage_store.MontageStorage,
) -> tuple[str | None, JSONResponse | None]:
    # Inspect raw_path (decoded once and twice) so %2e%2e / %5c / %2f tricks are caught before normalization.
    raw_tail = _raw_files_tail(request)
    if raw_tail is not None:
        once = unquote(raw_tail)
        twice = unquote(once)
        for view in (raw_tail, once, twice):
            try:
                _check_safe_rel_segments(view)
            except ValueError as exc:
                return None, _error("Invalid or forbidden file path.", str(exc), 400)

    try:
        parts = _check_safe_rel_segments(rel_path)
    except ValueError as exc:
        return None, _error("Invalid or forbidden file path.", str(exc), 400)

    try:
        job_dir_candidate = store.get_local_path(job_id)
    except ValueError as exc:
        return None, _error("Invalid or forbidden file path.", str(exc), 400)

    if isinstance(store, montage_store.LocalMontageStorage):
        root_real = os.path.realpath(store.root_dir)
        job_entry = os.path.join(root_real, job_id)
        if os.path.islink(job_entry):
            return None, _error("Symlinks are forbidden.", "PATH_TRAVERSAL", 403)

    job_dir_real = os.path.realpath(job_dir_candidate)
    if not os.path.isdir(job_dir_real):
        return None, _error(f"Montage job '{job_id}' not found.", "MONTAGE_JOB_NOT_FOUND", 404)

    # Walk every segment explicitly and reject symlinks even if pointing within job_dir.
    cur = job_dir_real
    for part in parts:
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            return None, _error("Symlinks are forbidden.", "PATH_TRAVERSAL", 403)

    target_real = os.path.realpath(cur)
    if target_real == job_dir_real or os.path.commonpath([job_dir_real, target_real]) != job_dir_real:
        return None, _error("Path escapes job directory.", "PATH_TRAVERSAL", 403)

    if not os.path.isfile(target_real):
        return None, _error("File not found.", "FILE_NOT_FOUND", 404)
    return target_real, None


@router.get("/montage", response_class=HTMLResponse)
@router.get("/montage/", response_class=HTMLResponse)
async def montage_page() -> HTMLResponse:
    return _render_montage_page()


@router.get("/montage/api/jobs")
async def list_montage_jobs() -> dict[str, Any]:
    store = _get_storage()
    jobs = montage_store.list_jobs(storage=store)
    return {"jobs": [_serialize_job(j, store) for j in jobs]}


@router.post("/montage/api/jobs")
async def create_montage_job(request: Request) -> JSONResponse:
    body, err = await _read_optional_json_object(request)
    if err is not None:
        return err
    assert body is not None

    title = str(body.get("title") or "").strip()
    if not title:
        return _error("title is required.", "TITLE_REQUIRED", 422, field="title")

    raw_channel = body.get("channel_id")
    channel_id = str(raw_channel).strip().lower() or None if raw_channel is not None else None
    raw_lang = body.get("language")
    language = (str(raw_lang).strip().lower() or "ar") if raw_lang is not None else "ar"

    store = _get_storage()
    try:
        job = montage_store.create_job(title, channel_id=channel_id, storage=store)
    except ValueError as exc:
        return _error(str(exc), str(exc), 422)

    def _set_language(doc: dict[str, Any]) -> None:
        doc["language"] = language

    job = montage_store.update_job(job["job_id"], _set_language, storage=store)
    return JSONResponse(_serialize_job(job, store), status_code=201)


def _montage_queue_jobs(job_id: str) -> list[dict[str, Any]]:
    snap = job_queue.queue.snapshot()
    out: list[dict[str, Any]] = []
    for bucket in ("running", "queued", "recent"):
        for qjob in snap.get(bucket) or []:
            if isinstance(qjob, dict) and str(qjob.get("reel_id") or "") == job_id:
                out.append(qjob)
    return out


def _build_status_payload(job: dict[str, Any], store: montage_store.MontageStorage) -> dict[str, Any]:
    job_id = str(job.get("job_id") or "")
    qjobs = _montage_queue_jobs(job_id)
    active = [q for q in qjobs if q.get("status") in ("running", "queued")]
    return {
        "job_id": job_id,
        "title": job.get("title"),
        "channel_id": job.get("channel_id"),
        "status": job.get("status"),
        "edl_revision": job.get("edl_revision", 0),
        "proxy_edl_revision": job.get("proxy_edl_revision"),
        "approved_edl_revision": job.get("approved_edl_revision"),
        "proxy_approved": _has_valid_proxy_approval(job),
        "metrics": job.get("metrics") or {},
        "updated_at": job.get("updated_at"),
        "error": job.get("error"),
        "active_queue_jobs": active,
        "queue_jobs": qjobs,
        "file_urls": _serialize_job(job, store).get("file_urls"),
    }


def _enqueue_proxy_render(job_id: str, job: dict[str, Any], store: montage_store.MontageStorage) -> dict[str, Any]:
    if montage_store.load_edl(job_id, storage=store) is None or int(job.get("edl_revision") or 0) < 1:
        raise ValueError("EDL_MISSING")

    async def _runner(qjob: dict[str, Any]) -> str:
        jid = str(qjob["id"])

        def _on_progress(pct: int, stage: str, msg: str) -> None:
            job_queue.queue.update_progress(jid, pct, message=msg, stage=stage)

        result = await asyncio.to_thread(
            montage_render.render_montage,
            job_id,
            mode="proxy",
            storage=store,
            on_progress=_on_progress,
            job_id_queue=jid,
        )
        return f"Proxy ready for EDL rev {result.get('edl_revision')}"

    enq = job_queue.queue.enqueue(
        lane="render",
        job_type="montage_proxy",
        reel_id=job_id,
        title=f"Montage proxy: {job.get('title') or job_id}",
        runner=_runner,
    )
    return {
        "status": "queued",
        "job_id": job_id,
        "edl_revision": job.get("edl_revision", 0),
        "deduplicated": enq["deduplicated"],
        "queue_job": enq["job"],
    }


def _enqueue_final_render(job_id: str, job: dict[str, Any], store: montage_store.MontageStorage) -> dict[str, Any]:
    if not _has_valid_proxy_approval(job):
        raise ValueError("PROXY_APPROVAL_REQUIRED")

    async def _runner(qjob: dict[str, Any]) -> str:
        jid = str(qjob["id"])
        live_job = montage_store.load_job(job_id, storage=store)
        if not _has_valid_proxy_approval(live_job):
            raise RuntimeError("PROXY_APPROVAL_REQUIRED: EDL changed before final render started.")

        def _on_progress(pct: int, stage: str, msg: str) -> None:
            job_queue.queue.update_progress(jid, pct, message=msg, stage=stage)

        result = await asyncio.to_thread(
            montage_render.render_montage,
            job_id,
            mode="final",
            storage=store,
            on_progress=_on_progress,
            job_id_queue=jid,
        )
        return f"Final render ready for EDL rev {result.get('edl_revision')}"

    enq = job_queue.queue.enqueue(
        lane="render",
        job_type="montage_final",
        reel_id=job_id,
        title=f"Montage final: {job.get('title') or job_id}",
        runner=_runner,
    )
    return {
        "status": "queued",
        "job_id": job_id,
        "edl_revision": job.get("edl_revision", 0),
        "deduplicated": enq["deduplicated"],
        "queue_job": enq["job"],
    }


@router.get("/montage/api/jobs/{job_id}")
async def get_montage_job(job_id: str, request: Request) -> JSONResponse:
    store = _get_storage()
    job, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err
    assert job is not None
    return JSONResponse(_serialize_job(job, store), status_code=200)


@router.get("/montage/api/jobs/{job_id}/status")
async def get_montage_job_status(job_id: str, request: Request) -> JSONResponse:
    store = _get_storage()
    job, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err
    assert job is not None
    return JSONResponse(_build_status_payload(job, store), status_code=200)


@router.post("/montage/api/jobs/{job_id}/takes")
async def upload_montage_takes(
    job_id: str,
    request: Request,
    files: Optional[List[UploadFile]] = File(None),
    file: Optional[UploadFile] = File(None),
) -> JSONResponse:
    store = _get_storage()
    _, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err

    incoming: list[UploadFile] = []
    if files:
        incoming.extend(files)
    if file:
        incoming.append(file)
    if not incoming:
        return _error("No files provided.", "NO_FILES", 400)

    validated_uploads: list[tuple[UploadFile, str]] = []
    for up in incoming:
        try:
            clean_name, _ = _validate_upload_filename(up.filename or "")
        except ValueError as exc:
            code = str(exc)
            return _error(
                f"Rejected upload filename {up.filename!r}: {code}. Allowed: {list(montage_store.ALLOWED_RAW_EXTS)}",
                code,
                400,
            )
        validated_uploads.append((up, clean_name))

    staging_dir: str | None = None
    if isinstance(store, montage_store.LocalMontageStorage):
        staging_dir = store.get_local_path(job_id)
        os.makedirs(staging_dir, exist_ok=True)

    added: list[dict[str, Any]] = []
    max_bytes = _max_upload_bytes()
    max_mb = MONTAGE_MAX_UPLOAD_MB
    for up, clean_name in validated_uploads:
        tmp_path: str | None = None
        try:
            fd, tmp_path = tempfile.mkstemp(dir=staging_dir, prefix=".upload_", suffix=".tmp")
            total_bytes = 0
            with os.fdopen(fd, "wb") as dst:
                while True:
                    chunk = await up.read(_CHUNK_BYTES)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        return _error(
                            f"Upload {clean_name!r} exceeds the {max_mb} MB limit.",
                            "UPLOAD_TOO_LARGE",
                            413,
                        )
                    dst.write(chunk)
            take = await asyncio.to_thread(
                montage_store.add_take,
                job_id,
                clean_name,
                tmp_path,
                storage=store,
            )
            take_out = dict(take)
            stream_url = _ref_to_stream_url(job_id, take, store)
            if stream_url:
                take_out["url"] = stream_url
            added.append(take_out)
        except ValueError as exc:
            return _error(str(exc), str(exc), 400)
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            try:
                await up.close()
            except Exception:
                pass

    return JSONResponse({"job_id": job_id, "takes": added}, status_code=201)


@router.post("/montage/api/jobs/{job_id}/analyze")
async def enqueue_montage_analyze(job_id: str, request: Request) -> JSONResponse:
    body, err = await _read_optional_json_object(request)
    if err is not None:
        return err
    assert body is not None

    store = _get_storage()
    job, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err
    assert job is not None

    if not (job.get("takes") or []):
        return _error("Upload at least one take before analyzing.", "NO_TAKES", 409)

    raw_lang = body.get("language")
    language = (str(raw_lang).strip().lower() or None) if raw_lang is not None else None
    resolved_lang = language or str(job.get("language") or "ar")

    async def _runner(qjob: dict[str, Any]) -> str:
        jid = str(qjob["id"])
        job_queue.queue.update_progress(jid, 10, message="Analyzing takes and running ASR…", stage="analyzing")
        async with job_queue.acquire_gpu_vram_lock():
            result = await asyncio.to_thread(
                montage_analysis.analyze_job,
                job_id,
                language=resolved_lang,
                storage=store,
                job_id_queue=jid,
            )
        return f"Analyzed {len(result.get('takes') or [])} take(s)"

    enq = job_queue.queue.enqueue(
        lane="gpu",
        job_type="montage_analyze",
        reel_id=job_id,
        title=f"Montage analyze: {job.get('title') or job_id}",
        runner=_runner,
    )
    return JSONResponse(
        {
            "status": "queued",
            "job_id": job_id,
            "deduplicated": enq["deduplicated"],
            "queue_job": enq["job"],
        },
        status_code=202,
    )


@router.get("/montage/api/jobs/{job_id}/analysis")
async def get_montage_analysis(job_id: str, request: Request) -> JSONResponse:
    store = _get_storage()
    _, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err

    key = f"{job_id}/analysis/analysis.json"
    if not store.exists(key):
        return _error("Analysis not available yet.", "ANALYSIS_NOT_FOUND", 404)
    try:
        with open(store.get_local_path(key), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        return _error(f"Failed to read analysis: {exc}", "ANALYSIS_READ_ERROR", 500)
    return JSONResponse(data, status_code=200)


@router.post("/montage/api/jobs/{job_id}/request-agent-specs")
async def request_agent_specs(job_id: str, request: Request) -> JSONResponse:
    body, err = await _read_optional_json_object(request)
    if err is not None:
        return err
    assert body is not None

    store = _get_storage()
    job, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err
    assert job is not None

    raw_assignee = body.get("assignee_role") if body.get("assignee_role") is not None else body.get("assignee", "muse")
    assignee_role = agent_tasks.normalize_role(raw_assignee)
    if assignee_role not in agent_tasks.VALID_ASSIGNEE_ROLES:
        return _error(
            f"assignee_role must be one of {list(agent_tasks.VALID_ASSIGNEE_ROLES)}.",
            "INVALID_ASSIGNEE",
            422,
            field="assignee_role",
        )

    analysis_url = f"/montage/api/jobs/{job_id}/analysis"
    edl_url = f"/montage/api/jobs/{job_id}/edl"
    extra_notes = str(body.get("notes") or body.get("topic") or "").strip()
    topic = f"Read analysis at GET {analysis_url} and submit validated EDL to PUT {edl_url}."
    if extra_notes:
        topic = f"{topic}\n\nNotes: {extra_notes}"

    task_title = str(body.get("title") or "").strip() or f"Montage EDL specs: {job.get('title') or job_id}"
    actor_role, role_err = _actor_role_from_request(request)
    if role_err is not None:
        return role_err
    assert actor_role is not None

    try:
        task = agent_tasks.create_task(
            {
                "kind": "montage",
                "assignee_role": assignee_role,
                "reel_id": job_id,
                "channel_id": job.get("channel_id") or "taaraf",
                "title": task_title,
                "topic": topic,
                "hook": str(body.get("hook") or "").strip(),
            },
            actor_role=actor_role,
            tasks_path=agent_tasks.DEFAULT_TASKS_PATH,
        )
    except agent_tasks.AgentTaskError as exc:
        return _error(exc.message, exc.code, exc.status_code, **exc.extra)

    def _record_task_ref(doc: dict[str, Any]) -> None:
        refs = list(doc.get("agent_tasks") or [])
        refs.append({
            "task_id": task["id"],
            "assignee_role": assignee_role,
            "created_at": task["created_at"],
        })
        doc["agent_tasks"] = refs

    montage_store.update_job(job_id, _record_task_ref, storage=store)
    return JSONResponse(
        {
            "status": "ok",
            "task_id": task["id"],
            "task": task,
            "analysis_url": analysis_url,
            "edl_url": edl_url,
        },
        status_code=201,
    )


@router.get("/montage/api/jobs/{job_id}/edl")
async def get_montage_edl(job_id: str, request: Request) -> JSONResponse:
    store = _get_storage()
    job, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err
    assert job is not None

    edl = montage_store.load_edl(job_id, storage=store)
    if edl is None:
        return _error("EDL not created yet.", "EDL_NOT_FOUND", 404)
    return JSONResponse(
        {
            "job_id": job_id,
            "edl_revision": job.get("edl_revision", 0),
            "edl_sha256": job.get("edl_sha256"),
            "proxy_edl_revision": job.get("proxy_edl_revision"),
            "approved_edl_revision": job.get("approved_edl_revision"),
            "edl": edl,
        },
        status_code=200,
    )


@router.put("/montage/api/jobs/{job_id}/edl")
async def put_montage_edl(job_id: str, request: Request) -> JSONResponse:
    body, err = await _read_optional_json_object(request)
    if err is not None:
        return err
    assert body is not None

    store = _get_storage()
    job, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err
    assert job is not None

    takes_by_id = {
        str(take["take_id"]): take
        for take in (job.get("takes") or [])
        if isinstance(take, dict) and take.get("take_id")
    }
    try:
        validated = montage_edl.validate_edl(body, takes_by_id)
    except montage_edl.EdlValidationError as exc:
        return _error(
            exc.message,
            "EDL_VALIDATION_ERROR",
            422,
            field=exc.field,
            detail=str(exc),
        )

    updated = montage_store.save_edl_version(job_id, validated, storage=store)
    return JSONResponse(
        {
            "job_id": job_id,
            "edl_revision": updated.get("edl_revision", 0),
            "edl_sha256": updated.get("edl_sha256"),
            "proxy_edl_revision": updated.get("proxy_edl_revision"),
            "approved_edl_revision": updated.get("approved_edl_revision"),
            "edl": validated,
        },
        status_code=200,
    )


@router.post("/montage/api/jobs/{job_id}/proxy")
async def enqueue_montage_proxy(job_id: str, request: Request) -> JSONResponse:
    store = _get_storage()
    job, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err
    assert job is not None

    try:
        payload = _enqueue_proxy_render(job_id, job, store)
    except ValueError as exc:
        if str(exc) == "EDL_MISSING":
            return _error("Create or save a valid EDL before rendering proxy.", "EDL_MISSING", 409)
        return _error(str(exc), str(exc), 400)
    return JSONResponse(payload, status_code=202)


@router.post("/montage/api/jobs/{job_id}/approve")
async def approve_montage_proxy(job_id: str, request: Request) -> JSONResponse:
    body, err = await _read_optional_json_object(request)
    if err is not None:
        return err
    assert body is not None

    store = _get_storage()
    _, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err

    actor_role, role_err = _actor_role_from_request(request)
    if role_err is not None:
        return role_err
    assert actor_role is not None

    reviewer = str(body.get("reviewer") or "").strip() or actor_role
    notes = str(body.get("notes") or "")
    try:
        updated = montage_store.approve_proxy(
            job_id,
            reviewer=reviewer,
            notes=notes,
            storage=store,
        )
    except ValueError as exc:
        code = str(exc)
        if code in ("PROXY_STALE_OR_MISSING", "PROXY_FILES_MISSING"):
            return _error(
                "Proxy is stale or missing for the current EDL revision.",
                "PROXY_STALE_OR_MISSING",
                409,
            )
        return _error(code, code, 400)

    return JSONResponse(_serialize_job(updated, store), status_code=200)


@router.post("/montage/api/jobs/{job_id}/render")
async def enqueue_montage_final_render(job_id: str, request: Request) -> JSONResponse:
    store = _get_storage()
    job, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err
    assert job is not None

    try:
        payload = _enqueue_final_render(job_id, job, store)
    except ValueError as exc:
        if str(exc) == "PROXY_APPROVAL_REQUIRED":
            return _error(
                "Proxy approval for the current EDL revision is required before final render.",
                "PROXY_APPROVAL_REQUIRED",
                409,
                edl_revision=job.get("edl_revision", 0),
                approved_edl_revision=job.get("approved_edl_revision"),
            )
        return _error(str(exc), str(exc), 400)
    return JSONResponse(payload, status_code=202)


@router.post("/montage/api/jobs/{job_id}/review")
async def review_montage_job(job_id: str, request: Request) -> JSONResponse:
    body, err = await _read_optional_json_object(request)
    if err is not None:
        return err
    assert body is not None

    publish_ready = body.get("publish_ready")
    if not isinstance(publish_ready, bool):
        return _error("publish_ready must be a boolean.", "INVALID_PUBLISH_READY", 422, field="publish_ready")

    store = _get_storage()
    _, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err

    actor_role, role_err = _actor_role_from_request(request)
    if role_err is not None:
        return role_err
    assert actor_role is not None

    reviewer = str(body.get("reviewer") or "").strip() or actor_role
    notes = str(body.get("notes") or "")
    try:
        updated = montage_store.record_human_review(
            job_id,
            publish_ready=publish_ready,
            reviewer=reviewer,
            notes=notes,
            storage=store,
        )
    except (TypeError, ValueError) as exc:
        return _error(str(exc), "INVALID_REVIEW", 400)

    return JSONResponse(_serialize_job(updated, store), status_code=200)


@router.api_route("/montage/api/jobs/{job_id}/files/{rel_path:path}", methods=["GET", "HEAD"])
async def get_montage_file(job_id: str, rel_path: str, request: Request):
    store = _get_storage()
    _, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err

    target_real, file_err = _resolve_safe_job_file(request, job_id, rel_path, store)
    if file_err is not None:
        return file_err
    assert target_real is not None

    ext = os.path.splitext(target_real)[1].lower()
    mime_type = _EXTRA_MIME_TYPES.get(ext) or mimetypes.guess_type(target_real)[0] or "application/octet-stream"
    safe_name = _SAFE_HEADER_NAME_RE.sub("_", os.path.basename(target_real))
    return FileResponse(
        target_real,
        media_type=mime_type,
        headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
    )


@router.delete("/montage/api/jobs/{job_id}")
async def delete_montage_job(job_id: str, request: Request) -> JSONResponse:
    store = _get_storage()
    _, err = _load_job_or_error(job_id, store, request)
    if err is not None:
        return err

    snap = job_queue.queue.snapshot()
    active = [
        j
        for bucket in ("running", "queued")
        for j in (snap.get(bucket) or [])
        if isinstance(j, dict)
        and j.get("reel_id") == job_id
        and j.get("status") in ("queued", "running")
    ]
    if active:
        return _error(
            f"Montage job '{job_id}' has active queued or running work; cancel it before deleting.",
            "JOB_ACTIVE",
            409,
            active_job_ids=[j.get("id") for j in active],
        )

    try:
        deleted = montage_store.delete_job(job_id, storage=store)
    except ValueError as exc:
        return _error(str(exc), str(exc), 400)
    if not deleted:
        return _error(f"Montage job '{job_id}' not found.", "MONTAGE_JOB_NOT_FOUND", 404)
    return JSONResponse({"status": "deleted", "job_id": job_id}, status_code=200)
