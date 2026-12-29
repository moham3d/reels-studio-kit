from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ.setdefault("REELS_API_KEY", "test-master-key-for-montage-routes-1234567890")

import agent_tasks
import job_queue
import montage_analysis
import montage_render
import montage_store
import reels_session
import server


def _make_synthetic_mp4(path: Path, *, duration_sec: float = 1.2) -> Path:
    cmd = [
        "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"color=c=navy:s=320x240:r=30:d={duration_sec}",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration_sec}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
    return path


def _valid_edl(in_sec: float = 0.0, out_sec: float = 0.8, aspects: list[str] | None = None) -> dict[str, Any]:
    return {
        "edl_version": 1,
        "aspect_outputs": aspects or ["9:16"],
        "audio": {
            "normalize_lufs": -14.0,
            "true_peak_db": -1.5,
            "crossfade_ms": 20,
        },
        "clips": [
            {
                "clip_id": "c1",
                "take_id": "t1",
                "in_sec": in_sec,
                "out_sec": out_sec,
                "crop_9_16": {"x": 0.5, "y": 0.5},
                "crop_16_9": {"x": 0.5, "y": 0.5},
            }
        ],
        "dropped": [],
        "captions": [
            {
                "word": "مرحبا",
                "take_id": "t1",
                "src_start": in_sec,
                "src_end": min(out_sec, in_sec + 0.4),
                "verified_text": "مرحبا",
                "confidence": 0.95,
            }
        ],
    }


@pytest.fixture
def montage_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    montage_root = tmp_path / "montage"
    montage_root.mkdir()
    tasks_path = tmp_path / "agent_tasks.json"
    import api_keys

    keys_path = tmp_path / "api_keys.json"
    queue_path = tmp_path / "queue.json"
    isolated_queue = job_queue.DualLaneQueue(persist_path=str(queue_path), gpu_concurrency=1)

    monkeypatch.setattr(montage_store, "DEFAULT_MONTAGE_ROOT", str(montage_root))
    monkeypatch.setattr(agent_tasks, "DEFAULT_TASKS_PATH", str(tasks_path))
    monkeypatch.setattr(api_keys, "DEFAULT_KEYS_PATH", str(keys_path))
    monkeypatch.setattr(job_queue, "queue", isolated_queue)

    def _fake_whisper(wav_path: str, language: str = "ar", timestamps: str = "word", **kwargs: Any) -> dict[str, Any]:
        return {
            "text": "مرحبا بكم",
            "timestamp_kind": "word",
            "words": [
                {"text": "مرحبا", "start": 0.05, "end": 0.4, "confidence": 0.96},
                {"text": "بكم", "start": 0.45, "end": 0.8, "confidence": 0.92},
            ],
        }

    monkeypatch.setattr(montage_analysis.caption_asr, "transcribe_local_whisper", _fake_whisper)
    monkeypatch.setattr(
        montage_analysis.caption_asr,
        "transcribe_segments_local_whisper",
        lambda wav_path, segments, language="ar", **kwargs: _fake_whisper(wav_path, language=language, **kwargs),
    )
    headers = {"X-Api-Key": server.API_KEY}

    with TestClient(server.app) as client:
        yield {
            "client": client,
            "headers": headers,
            "root": montage_root,
            "tasks_path": tasks_path,
            "keys_path": keys_path,
            "queue": isolated_queue,
            "tmp_path": tmp_path,
        }


def test_final_render_blocked_without_proxy_approval_and_after_edl_edit(
    montage_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client: TestClient = montage_env["client"]
    headers = montage_env["headers"]
    q: job_queue.DualLaneQueue = montage_env["queue"]

    # Create job
    r_create = client.post(
        "/montage/api/jobs",
        json={"title": "Gate test job", "channel_id": "taaraf", "language": "ar"},
        headers=headers,
    )
    assert r_create.status_code == 201, r_create.text
    job = r_create.json()
    job_id = job["job_id"]
    assert job_id.startswith("mt_")

    # Upload synthetic take
    take_path = _make_synthetic_mp4(montage_env["tmp_path"] / "take1.mp4", duration_sec=1.2)
    with take_path.open("rb") as f:
        r_up = client.post(
            f"/montage/api/jobs/{job_id}/takes",
            files=[("files", ("take1.mp4", f, "video/mp4"))],
            headers=headers,
        )
    assert r_up.status_code == 201, r_up.text
    assert len(r_up.json()["takes"]) == 1

    # Analyze to probe duration_sec and produce analysis.json
    r_an = client.post(f"/montage/api/jobs/{job_id}/analyze", headers=headers)
    assert r_an.status_code == 202, r_an.text
    qjob_an = r_an.json()["queue_job"]["id"]
    done_an = client.portal.call(q.wait_for, qjob_an, 30.0)
    assert done_an and done_an["status"] == "done", done_an

    r_analysis = client.get(f"/montage/api/jobs/{job_id}/analysis", headers=headers)
    assert r_analysis.status_code == 200
    assert r_analysis.json()["timestamp_kind"] == "word"

    # PUT EDL v1
    r_edl1 = client.put(f"/montage/api/jobs/{job_id}/edl", json=_valid_edl(0.0, 0.9), headers=headers)
    assert r_edl1.status_code == 200, r_edl1.text
    rev1 = r_edl1.json()["edl_revision"]
    assert rev1 >= 1

    # Final render blocked before proxy approval
    r_render_blocked = client.post(f"/montage/api/jobs/{job_id}/render", headers=headers)
    assert r_render_blocked.status_code == 409
    assert r_render_blocked.json()["error_code"] == "PROXY_APPROVAL_REQUIRED"

    # Approve blocked before proxy exists
    r_approve_missing = client.post(f"/montage/api/jobs/{job_id}/approve", json={"notes": "nope"}, headers=headers)
    assert r_approve_missing.status_code == 409
    assert r_approve_missing.json()["error_code"] == "PROXY_STALE_OR_MISSING"

    # Render proxy v1
    r_proxy = client.post(f"/montage/api/jobs/{job_id}/proxy", headers=headers)
    assert r_proxy.status_code == 202, r_proxy.text
    qjob_proxy = r_proxy.json()["queue_job"]["id"]
    done_proxy = client.portal.call(q.wait_for, qjob_proxy, 60.0)
    assert done_proxy and done_proxy["status"] == "done", done_proxy

    # Proxy file is served safely
    r_proxy_file = client.get(f"/montage/api/jobs/{job_id}/files/proxy/proxy_9x16.mp4", headers=headers)
    assert r_proxy_file.status_code == 200
    assert len(r_proxy_file.content) > 100

    # Approve proxy v1 succeeds
    r_approve = client.post(f"/montage/api/jobs/{job_id}/approve", json={"notes": "looks great"}, headers=headers)
    assert r_approve.status_code == 200, r_approve.text
    assert r_approve.json()["approved_edl_revision"] == rev1

    # Edit EDL to v2 -> invalidates approval
    r_edl2 = client.put(f"/montage/api/jobs/{job_id}/edl", json=_valid_edl(0.1, 0.8), headers=headers)
    assert r_edl2.status_code == 200, r_edl2.text
    rev2 = r_edl2.json()["edl_revision"]
    assert rev2 == rev1 + 1
    assert r_edl2.json()["approved_edl_revision"] is None

    # Approving stale proxy returns 409 PROXY_STALE_OR_MISSING
    r_approve_stale = client.post(f"/montage/api/jobs/{job_id}/approve", headers=headers)
    assert r_approve_stale.status_code == 409
    assert r_approve_stale.json()["error_code"] == "PROXY_STALE_OR_MISSING"

    # Final render blocked again after EDL edit!
    r_render_blocked_2 = client.post(f"/montage/api/jobs/{job_id}/render", headers=headers)
    assert r_render_blocked_2.status_code == 409
    assert r_render_blocked_2.json()["error_code"] == "PROXY_APPROVAL_REQUIRED"

    # After proxy v2 + approval, final render enqueues (stubbed final renderer to keep test fast)
    r_proxy2 = client.post(f"/montage/api/jobs/{job_id}/proxy", headers=headers)
    assert r_proxy2.status_code == 202
    done_proxy2 = client.portal.call(q.wait_for, r_proxy2.json()["queue_job"]["id"], 60.0)
    assert done_proxy2 and done_proxy2["status"] == "done", done_proxy2

    r_approve2 = client.post(f"/montage/api/jobs/{job_id}/approve", headers=headers)
    assert r_approve2.status_code == 200
    assert r_approve2.json()["approved_edl_revision"] == rev2

    calls: list[tuple[str, str | None]] = []

    def _stub_render(jid: str, *, mode: str, storage=None, on_progress=None, job_id_queue=None):
        calls.append((mode, job_id_queue))
        return {"job_id": jid, "mode": mode, "status": "rendered"}

    monkeypatch.setattr(montage_render, "render_montage", _stub_render)
    r_final = client.post(f"/montage/api/jobs/{job_id}/render", headers=headers)
    assert r_final.status_code == 202, r_final.text
    final_qid = r_final.json()["queue_job"]["id"]
    done_final = client.portal.call(q.wait_for, final_qid, 30.0)
    assert done_final and done_final["status"] == "done", done_final
    assert calls == [("final", final_qid)]


def test_request_agent_specs_creates_montage_task(montage_env: dict[str, Any]) -> None:
    client: TestClient = montage_env["client"]
    headers = montage_env["headers"]
    tasks_path: Path = montage_env["tasks_path"]
    keys_path: Path = montage_env["keys_path"]

    assert "montage" in agent_tasks.VALID_KINDS

    r_create = client.post("/montage/api/jobs", json={"title": "Specs job"}, headers=headers)
    assert r_create.status_code == 201
    job_id = r_create.json()["job_id"]

    # Seed probed take and analysis so scoped agent can exercise GET /analysis + PUT /edl
    storage = montage_store.LocalMontageStorage(str(montage_env["root"]))
    montage_store.add_take(job_id, "take1.mp4", b"fake-bytes", storage=storage)
    montage_store.update_job(
        job_id,
        lambda d: d["takes"][0].__setitem__("duration_sec", 2.0),
        storage=storage,
    )
    storage.put_bytes(
        f"{job_id}/analysis/analysis.json",
        json.dumps({"job_id": job_id, "timestamp_kind": "word", "takes": []}).encode("utf-8"),
    )

    r_req = client.post(
        f"/montage/api/jobs/{job_id}/request-agent-specs",
        json={"assignee_role": "gemini", "notes": "Cut dead air"},
        headers=headers,
    )
    assert r_req.status_code == 201, r_req.text
    body = r_req.json()
    task_id = body["task_id"]
    assert task_id

    saved = agent_tasks.get_task(task_id, tasks_path=str(tasks_path))
    assert saved["kind"] == "montage"
    assert saved["assignee_role"] == "gemini"
    assert f"/montage/api/jobs/{job_id}/analysis" in saved["topic"]
    assert f"/montage/api/jobs/{job_id}/edl" in saved["topic"]

    # Scoped key with montage read+edl can read analysis and update EDL, but cannot approve/render/delete
    import api_keys

    g_key = api_keys.issue_key("g-montage", ["*"], ["reels:montage:read", "reels:montage:edl"], keys_path=str(keys_path))
    agent_headers = {"Authorization": f"Bearer {g_key['api_key']}"}
    assert client.get(f"/montage/api/jobs/{job_id}/analysis", headers=agent_headers).status_code == 200
    assert client.put(f"/montage/api/jobs/{job_id}/edl", json=_valid_edl(0.0, 1.0), headers=agent_headers).status_code == 200
    assert client.post(f"/montage/api/jobs/{job_id}/approve", headers=agent_headers).status_code == 403
    assert client.post(f"/montage/api/jobs/{job_id}/render", headers=agent_headers).status_code == 403
    assert client.delete(f"/montage/api/jobs/{job_id}", headers=agent_headers).status_code == 403

    # Channel-scoped key cannot read/write a job outside its channel
    scoped_key = api_keys.issue_key("g-other", ["otherch"], ["reels:montage:read", "reels:montage:edl"], keys_path=str(keys_path))
    scoped_headers = {"Authorization": f"Bearer {scoped_key['api_key']}"}
    assert client.get(f"/montage/api/jobs/{job_id}/analysis", headers=scoped_headers).status_code == 403
    assert client.put(f"/montage/api/jobs/{job_id}/edl", json=_valid_edl(0.0, 1.0), headers=scoped_headers).status_code == 403

    delivered = agent_tasks.deliver_task(
        task_id,
        actor_role="gemini",
        note="EDL submitted",
        tasks_path=str(tasks_path),
    )
    assert delivered["status"] == "delivered"


def test_no_publish_endpoint_exists(montage_env: dict[str, Any]) -> None:
    client: TestClient = montage_env["client"]
    headers = montage_env["headers"]

    r_create = client.post("/montage/api/jobs", json={"title": "No publish"}, headers=headers)
    job_id = r_create.json()["job_id"]

    r_pub = client.post(f"/montage/api/jobs/{job_id}/publish", headers=headers)
    assert r_pub.status_code in (404, 405)

    for route in server.app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/montage"):
            assert "publish" not in path.lower(), f"Forbidden publish route found under /montage: {path}"


def test_files_route_blocks_traversal(montage_env: dict[str, Any]) -> None:
    client: TestClient = montage_env["client"]
    headers = montage_env["headers"]
    root: Path = montage_env["root"]

    outside = montage_env["tmp_path"] / "secret.txt"
    outside.write_text("TOP_SECRET_DO_NOT_LEAK", encoding="utf-8")

    r_create = client.post("/montage/api/jobs", json={"title": "Traversal"}, headers=headers)
    job_id = r_create.json()["job_id"]
    job_dir = root / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    os.symlink(str(outside), str(job_dir / "link_escape"))
    os.symlink(str(job_dir / "job.json"), str(job_dir / "internal_link"))

    bad_paths = [
        "../../etc/passwd",
        "%2e%2e%2f%2e%2e%2fetc%2fpasswd",
        "%2e%2e/%2e%2e/secret.txt",
        "..%5c..%5csecret.txt",
        "%2fetc%2fpasswd",
        "%20/etc/passwd",
        "link_escape",
        "internal_link",
    ]
    for rel in bad_paths:
        resp = client.get(f"/montage/api/jobs/{job_id}/files/{rel}", headers=headers)
        assert resp.status_code in (400, 403, 404), f"Traversal path {rel!r} returned {resp.status_code}"
        assert "TOP_SECRET_DO_NOT_LEAK" not in resp.text


def test_edl_validation_returns_422_with_field(montage_env: dict[str, Any]) -> None:
    client: TestClient = montage_env["client"]
    headers = montage_env["headers"]
    storage = montage_store.LocalMontageStorage(str(montage_env["root"]))

    job_id = client.post("/montage/api/jobs", json={"title": "Validate"}, headers=headers).json()["job_id"]
    montage_store.add_take(job_id, "take1.mp4", b"fake", storage=storage)
    montage_store.update_job(
        job_id,
        lambda d: d["takes"][0].__setitem__("duration_sec", 1.0),
        storage=storage,
    )

    bad_edl = _valid_edl(0.0, 5.0)
    resp = client.put(f"/montage/api/jobs/{job_id}/edl", json=bad_edl, headers=headers)
    assert resp.status_code == 422, resp.text
    payload = resp.json()
    assert payload["error_code"] == "EDL_VALIDATION_ERROR"
    assert "clips[0].out_sec" in payload["field"]


def test_auth_html_cookie_review_and_delete(montage_env: dict[str, Any]) -> None:
    client: TestClient = montage_env["client"]
    headers = montage_env["headers"]
    storage = montage_store.LocalMontageStorage(str(montage_env["root"]))

    # HTML page is public; API requires auth
    r_html = client.get("/montage")
    assert r_html.status_code == 200
    assert "text/html" in r_html.headers.get("content-type", "")
    assert client.get("/montage/api/jobs").status_code == 401

    # Create job and add a file to test signed media cookie access
    job_id = client.post("/montage/api/jobs", json={"title": "Auth & review"}, headers=headers).json()["job_id"]
    storage.put_bytes(f"{job_id}/proxy/proxy_9x16.mp4", b"media-bytes")

    cookie_val, _ = reels_session.make(server.API_KEY)
    client.cookies.set(reels_session.COOKIE_NAME, cookie_val)
    try:
        assert client.get(f"/montage/api/jobs/{job_id}/files/proxy/proxy_9x16.mp4").status_code == 200
        assert client.get("/montage/api/jobs").status_code == 401
    finally:
        client.cookies.clear()

    # Upload rejects unsupported extension
    r_bad_up = client.post(
        f"/montage/api/jobs/{job_id}/takes",
        files=[("files", ("bad.mkv", b"nope", "video/x-matroska"))],
        headers=headers,
    )
    assert r_bad_up.status_code == 400

    # Review endpoint validates bool and saves review.json
    r_bad_rev = client.post(
        f"/montage/api/jobs/{job_id}/review",
        json={"publish_ready": "yes", "notes": "bad type"},
        headers=headers,
    )
    assert r_bad_rev.status_code == 422

    r_rev = client.post(
        f"/montage/api/jobs/{job_id}/review",
        json={"publish_ready": True, "notes": "clean cut"},
        headers=headers,
    )
    assert r_rev.status_code == 200
    assert r_rev.json()["review"]["publish_ready"] is True
    assert storage.exists(f"{job_id}/output/review.json")

    # Delete removes job folder
    r_del = client.delete(f"/montage/api/jobs/{job_id}", headers=headers)
    assert r_del.status_code == 200
    assert not (montage_env["root"] / job_id).exists()
    assert client.get(f"/montage/api/jobs/{job_id}", headers=headers).status_code == 404


def test_queued_final_render_rechecks_approval(
    montage_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client: TestClient = montage_env["client"]
    headers = montage_env["headers"]
    storage = montage_store.LocalMontageStorage(str(montage_env["root"]))
    q: job_queue.DualLaneQueue = montage_env["queue"]

    job_id = client.post("/montage/api/jobs", json={"title": "Race test"}, headers=headers).json()["job_id"]
    montage_store.add_take(job_id, "take1.mp4", b"fake", storage=storage)
    montage_store.update_job(
        job_id,
        lambda d: d["takes"][0].__setitem__("duration_sec", 2.0),
        storage=storage,
    )
    assert client.put(f"/montage/api/jobs/{job_id}/edl", json=_valid_edl(0.0, 1.0), headers=headers).status_code == 200
    proxy_meta = storage.put_bytes(f"{job_id}/proxy/proxy_9x16.mp4", b"proxy-v1")
    montage_store.record_proxy_rendered(
        job_id,
        proxy_edl_revision=1,
        files={"9:16": {"rel_path": "proxy/proxy_9x16.mp4", **proxy_meta}},
        storage=storage,
    )
    assert client.post(f"/montage/api/jobs/{job_id}/approve", headers=headers).status_code == 200

    # Block the render lane briefly so the EDL can be edited before the queued final runner starts
    gate_started = False
    calls: list[str] = []

    def _stub_render(jid: str, *, mode: str, storage=None, on_progress=None, job_id_queue=None):
        calls.append(mode)
        return {"job_id": jid, "mode": mode}

    monkeypatch.setattr(montage_render, "render_montage", _stub_render)

    import asyncio

    blocker_release = asyncio.Event()

    async def _hold_lane(_job: dict[str, Any]) -> str:
        nonlocal gate_started
        gate_started = True
        await blocker_release.wait()
        return "released"

    async def _start_blocker() -> None:
        q.enqueue("render", "test_hold", "hold", "hold", _hold_lane)
        await asyncio.sleep(0.05)

    async def _release_blocker() -> None:
        blocker_release.set()

    client.portal.call(_start_blocker)
    r_final = client.post(f"/montage/api/jobs/{job_id}/render", headers=headers)
    assert r_final.status_code == 202
    final_qid = r_final.json()["queue_job"]["id"]
    # Edit EDL while final render is queued
    r_edit = client.put(f"/montage/api/jobs/{job_id}/edl", json=_valid_edl(0.2, 1.0), headers=headers)
    assert r_edit.status_code == 200
    client.portal.call(_release_blocker)
    r_done = client.portal.call(q.wait_for, final_qid, 15.0) or {}
    assert gate_started
    assert r_done.get("status") == "error"
    assert "PROXY_APPROVAL_REQUIRED" in r_done.get("message", "")
    assert calls == []


def test_montage_page_html_smoke(montage_env: dict[str, Any]) -> None:
    import re

    client: TestClient = montage_env["client"]
    resp = client.get("/montage")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")
    html = resp.text

    assert 'class="shell"' in html
    assert "<!-- @shell -->" not in html
    assert 'data-nav="montage"' in html
    assert 'href="/montage"' in html
    assert 'id="loginDialog"' in html
    assert "/montage/api/jobs" in html
    assert re.search(r"\bon[a-z]+\s*=", html, re.IGNORECASE) is None
    assert "UI template pending" not in html
    assert re.search(r"<button\b[^>]*>[^<]*\bpublish\b[^<]*</button>", html, re.IGNORECASE) is None
    assert "/publish" not in html.lower()
    assert "on_speech_ratio" in html
    assert "max_drift_sec" in html
    assert "render_sec_per_output_min" in html
    assert "median_offset_ms" not in html


def test_channel_scoped_key_blocked_from_montage_api(
    montage_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types
    import channels
    import montage_routes

    client: TestClient = montage_env["client"]
    headers = montage_env["headers"]
    storage = montage_store.LocalMontageStorage(str(montage_env["root"]))

    job_id = client.post(
        "/montage/api/jobs",
        json={"title": "Owner job", "channel_id": "otherch"},
        headers=headers,
    ).json()["job_id"]
    storage.put_bytes(f"{job_id}/proxy/proxy_9x16.mp4", b"proxy-bytes")

    import api_keys

    fake_key = "rsk_taaraf_testsecret1234567890"
    monkeypatch.setattr(
        api_keys,
        "resolve_key",
        lambda tok: {
            "key_id": "rk_taaraf",
            "name": "taaraf-no-montage",
            "channels": ["taaraf"],
            "scopes": ["reels:read", "channels:read"],
            "is_master": False,
        } if tok == fake_key else None,
    )
    chk_headers = {"Authorization": f"Bearer {fake_key}"}

    blocked_requests = [
        ("GET", "/montage/api/jobs", None),
        ("POST", "/montage/api/jobs", {"title": "Hijack"}),
        ("GET", f"/montage/api/jobs/{job_id}", None),
        ("DELETE", f"/montage/api/jobs/{job_id}", None),
        ("POST", f"/montage/api/jobs/{job_id}/approve", {"reviewer": "mohamed"}),
        ("POST", f"/montage/api/jobs/{job_id}/review", {"publish_ready": True, "reviewer": "mohamed"}),
        ("POST", f"/montage/api/jobs/{job_id}/render", None),
        ("GET", f"/montage/api/jobs/{job_id}/files/proxy/proxy_9x16.mp4", None),
        ("POST", f"/montage/api/jobs/{job_id}/request-agent-specs", {"assignee_role": "gemini"}),
    ]
    for method, path, body in blocked_requests:
        resp = client.request(method, path, json=body, headers=chk_headers)
        assert resp.status_code == 403, f"{method} {path} returned {resp.status_code}: {resp.text}"
        assert resp.json().get("error_code") in ("SCOPE_FORBIDDEN", "OWNER_KEY_REQUIRED"), f"{method} {path}: {resp.text}"

    # Job remains intact after rejected DELETE
    assert client.get(f"/montage/api/jobs/{job_id}", headers=headers).status_code == 200

    # Defense in depth: _actor_role_from_request never escalates channel:* or missing/unknown roles to mohamed
    for bad_role in ("channel:taaraf", "", None, "unknown"):
        fake_req = types.SimpleNamespace(state=types.SimpleNamespace(agent_role=bad_role))
        role, err = montage_routes._actor_role_from_request(fake_req)
        assert role is None
        assert err is not None and err.status_code == 403
        assert json.loads(err.body.decode("utf-8"))["error_code"] == "ROLE_FORBIDDEN"


def test_channel_scoped_key_blocked_from_session_cookie_minting(
    montage_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import types
    import channels
    import reels_routes

    client: TestClient = montage_env["client"]
    headers = montage_env["headers"]
    storage = montage_store.LocalMontageStorage(str(montage_env["root"]))

    job_id = client.post("/montage/api/jobs", json={"title": "Session guard"}, headers=headers).json()["job_id"]
    storage.put_bytes(f"{job_id}/proxy/proxy_9x16.mp4", b"secret-proxy")

    import api_keys

    fake_key = "rsk_taaraf_sessiontest1234567890"
    monkeypatch.setattr(
        api_keys,
        "resolve_key",
        lambda tok: {
            "key_id": "rk_taaraf_sess",
            "name": "taaraf-sess",
            "channels": ["taaraf"],
            "scopes": ["reels:read"],
            "is_master": False,
        } if tok == fake_key else None,
    )
    client.cookies.clear()
    r_chk_session = client.post(
        "/reels/api/session",
        headers={"Authorization": f"Bearer {fake_key}"},
    )
    assert r_chk_session.status_code == 403, r_chk_session.text
    assert r_chk_session.json().get("error_code") == "OWNER_KEY_REQUIRED"
    assert reels_session.COOKIE_NAME not in r_chk_session.cookies
    assert client.get(f"/montage/api/jobs/{job_id}/files/proxy/proxy_9x16.mp4").status_code == 401

    # Defense in depth on api_create_session directly
    req_scoped = types.SimpleNamespace(state=types.SimpleNamespace(agent_role="channel:taaraf", scoped_channel_id="taaraf"))
    resp_scoped = asyncio.run(reels_routes.api_create_session(req_scoped))
    assert resp_scoped.status_code == 403
    assert json.loads(resp_scoped.body.decode("utf-8"))["error_code"] == "CHANNEL_FORBIDDEN"

    req_agent = types.SimpleNamespace(state=types.SimpleNamespace(agent_role="gemini", scoped_channel_id=None))
    resp_agent = asyncio.run(reels_routes.api_create_session(req_agent))
    assert resp_agent.status_code == 403
    assert json.loads(resp_agent.body.decode("utf-8"))["error_code"] == "ROLE_FORBIDDEN"

    # Master key can still mint a session cookie
    r_ok = client.post("/reels/api/session", headers=headers)
    assert r_ok.status_code == 200
    assert reels_session.COOKIE_NAME in r_ok.cookies


def test_upload_exceeding_max_mb_returns_413_and_cleans_temp(
    montage_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import montage_routes

    client: TestClient = montage_env["client"]
    headers = montage_env["headers"]
    root: Path = montage_env["root"]

    job_id = client.post("/montage/api/jobs", json={"title": "Upload cap"}, headers=headers).json()["job_id"]
    monkeypatch.setattr(montage_routes, "MONTAGE_MAX_UPLOAD_MB", 1)

    oversized = b"x" * (1024 * 1024 + 1)
    r_up = client.post(
        f"/montage/api/jobs/{job_id}/takes",
        files=[("files", ("big.mp4", oversized, "video/mp4"))],
        headers=headers,
    )
    assert r_up.status_code == 413, r_up.text
    assert r_up.json().get("error_code") == "UPLOAD_TOO_LARGE"

    job_dir = root / job_id
    leftovers = [p for p in job_dir.iterdir() if p.name.startswith(".upload_")]
    assert leftovers == []
    assert client.get(f"/montage/api/jobs/{job_id}", headers=headers).json()["takes"] == []


def test_delete_montage_job_blocked_while_active_in_queue(montage_env: dict[str, Any]) -> None:
    import asyncio

    client: TestClient = montage_env["client"]
    headers = montage_env["headers"]
    q: job_queue.DualLaneQueue = montage_env["queue"]

    job_running = client.post("/montage/api/jobs", json={"title": "Running job"}, headers=headers).json()["job_id"]
    job_queued = client.post("/montage/api/jobs", json={"title": "Queued job"}, headers=headers).json()["job_id"]

    release = asyncio.Event()

    async def _hold(_job: dict[str, Any]) -> str:
        await release.wait()
        return "done"

    async def _noop(_job: dict[str, Any]) -> str:
        return "done"

    async def _enqueue_pair() -> tuple[str, str]:
        enq1 = q.enqueue("render", "montage_proxy", job_running, "run", _hold)
        await asyncio.sleep(0.05)
        enq2 = q.enqueue("render", "montage_proxy", job_queued, "wait", _noop)
        return enq1["job"]["id"], enq2["job"]["id"]

    async def _release() -> None:
        release.set()

    qid1, qid2 = client.portal.call(_enqueue_pair)
    try:
        r_del_run = client.delete(f"/montage/api/jobs/{job_running}", headers=headers)
        assert r_del_run.status_code == 409, r_del_run.text
        assert r_del_run.json().get("error_code") == "JOB_ACTIVE"
        assert (montage_env["root"] / job_running).is_dir()

        r_del_q = client.delete(f"/montage/api/jobs/{job_queued}", headers=headers)
        assert r_del_q.status_code == 409, r_del_q.text
        assert r_del_q.json().get("error_code") == "JOB_ACTIVE"
        assert (montage_env["root"] / job_queued).is_dir()
    finally:
        client.portal.call(_release)
        client.portal.call(q.wait_for, qid1, 15.0)
        client.portal.call(q.wait_for, qid2, 15.0)

    assert client.delete(f"/montage/api/jobs/{job_running}", headers=headers).status_code == 200
    assert client.delete(f"/montage/api/jobs/{job_queued}", headers=headers).status_code == 200



def _mcp_call(client: TestClient, headers: dict[str, str], tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    resp = client.post(
        "/reels/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments or {}},
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_montage_status_route_and_mcp_tools(montage_env: dict[str, Any]) -> None:
    import api_keys
    import reels_mcp

    client: TestClient = montage_env["client"]
    headers: dict[str, str] = montage_env["headers"]
    keys_path: Path = montage_env["keys_path"]
    q = montage_env["queue"]

    # approve/review must NOT be exposed as MCP tools
    tool_names = {t["name"] for t in reels_mcp.MCP_TOOLS_SPEC}
    for expected in (
        "montage_list_jobs",
        "montage_get_job",
        "montage_get_status",
        "montage_get_analysis",
        "montage_get_edl",
        "montage_update_edl",
        "montage_render_proxy",
        "montage_render_final",
    ):
        assert expected in tool_names, f"Missing MCP tool {expected}"
    assert "montage_approve" not in tool_names
    assert "montage_review" not in tool_names

    # Create job on taaraf, upload take, analyze
    job_id = client.post(
        "/montage/api/jobs",
        json={"title": "MCP Trial", "channel_id": "taaraf"},
        headers=headers,
    ).json()["job_id"]
    other_job_id = client.post(
        "/montage/api/jobs",
        json={"title": "Other Channel", "channel_id": "doodle_twist"},
        headers=headers,
    ).json()["job_id"]

    take_bytes = _make_synthetic_mp4(montage_env["root"] / "_src_mcp.mp4", duration_sec=2.0).read_bytes()
    up = client.post(
        f"/montage/api/jobs/{job_id}/takes",
        files=[("files", ("t1.mp4", take_bytes, "video/mp4"))],
        headers=headers,
    )
    assert up.status_code == 201, up.text
    an = client.post(f"/montage/api/jobs/{job_id}/analyze", headers=headers)
    assert an.status_code == 202, an.text
    client.portal.call(q.wait_for, an.json()["queue_job"]["id"], 30.0)

    # REST /status endpoint works
    st = client.get(f"/montage/api/jobs/{job_id}/status", headers=headers)
    assert st.status_code == 200, st.text
    st_json = st.json()
    assert st_json["job_id"] == job_id
    assert st_json["proxy_approved"] is False
    assert isinstance(st_json["queue_jobs"], list)
    assert any(j["id"] == an.json()["queue_job"]["id"] for j in st_json["queue_jobs"])

    # Scoped key with taaraf + montage scopes
    taaraf_key = api_keys.issue_key(
        "taaraf-agent",
        ["taaraf"],
        ["mcp:access", "reels:montage:read", "reels:montage:edl", "render:proxy", "render:final"],
        keys_path=str(keys_path),
    )
    t_headers = {"Authorization": f"Bearer {taaraf_key['api_key']}"}

    # montage_list_jobs filters to allowed channels only
    lst = _mcp_call(client, t_headers, "montage_list_jobs")
    assert "error" not in lst, lst
    lst_payload = json.loads(lst["result"]["content"][0]["text"])
    listed_ids = {j["job_id"] for j in lst_payload["jobs"]}
    assert job_id in listed_ids
    assert other_job_id not in listed_ids

    # Cross-channel access rejected
    denied = _mcp_call(client, t_headers, "montage_get_job", {"job_id": other_job_id})
    assert denied.get("error") or denied.get("result", {}).get("isError"), denied

    # get_job / get_status / get_analysis / get_edl succeed
    for tool_name in ("montage_get_job", "montage_get_status", "montage_get_analysis", "montage_get_edl"):
        res = _mcp_call(client, t_headers, tool_name, {"job_id": job_id})
        assert not res.get("error") and not res.get("result", {}).get("isError"), f"{tool_name}: {res}"

    # update_edl succeeds and bumps revision
    upd = _mcp_call(client, t_headers, "montage_update_edl", {"job_id": job_id, "edl": _valid_edl(0.0, 1.0)})
    assert not upd.get("error") and not upd.get("result", {}).get("isError"), upd

    # render_final rejected before owner approval
    fin_blocked = _mcp_call(client, t_headers, "montage_render_final", {"job_id": job_id})
    assert fin_blocked.get("error") or fin_blocked.get("result", {}).get("isError"), fin_blocked
    assert "PROXY_APPROVAL_REQUIRED" in json.dumps(fin_blocked)

    # render_proxy succeeds
    px = _mcp_call(client, t_headers, "montage_render_proxy", {"job_id": job_id})
    assert not px.get("error") and not px.get("result", {}).get("isError"), px
    px_payload = json.loads(px["result"]["content"][0]["text"])
    client.portal.call(q.wait_for, px_payload["queue_job"]["id"], 60.0)
