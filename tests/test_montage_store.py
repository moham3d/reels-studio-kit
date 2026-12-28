from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from pathlib import Path

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import montage_store
from montage_store import (
    ALLOWED_RAW_EXTS,
    DEFAULT_MONTAGE_ROOT,
    LocalMontageStorage,
    MontageStorage,
    add_take,
    approve_proxy,
    create_job,
    delete_job,
    list_jobs,
    load_edl,
    load_job,
    record_human_review,
    record_proxy_rendered,
    save_edl_version,
    save_job,
)


def test_create_job_and_add_multiple_takes_checksummed(tmp_path: Path) -> None:
    storage = LocalMontageStorage(str(tmp_path))
    assert isinstance(storage, MontageStorage)
    assert ALLOWED_RAW_EXTS == (".mp4", ".mov")
    assert isinstance(DEFAULT_MONTAGE_ROOT, str) and DEFAULT_MONTAGE_ROOT

    job = create_job("Episode 1 raw takes", channel_id="unsealedtombs", storage=storage)
    job_id = job["job_id"]
    assert job_id.startswith("mt_")
    assert len(job_id) == 15
    assert job["title"] == "Episode 1 raw takes"
    assert job["channel_id"] == "unsealedtombs"
    assert job["edl_revision"] == 0
    assert job["approved_edl_revision"] is None

    job_json_path = Path(storage.get_local_path(f"{job_id}/job.json"))
    assert stat.S_IMODE(job_json_path.stat().st_mode) == 0o600

    take1_bytes = b"\x00\x00\x00\x18ftypmp42" + b"take-one-payload" * 16
    take1 = add_take(job_id, "take1.mp4", take1_bytes, storage=storage)
    assert take1["take_id"] == "t1"
    assert take1["storage_ref"].startswith(f"local://{job_id}/raw/")
    assert take1["sha256"] == hashlib.sha256(take1_bytes).hexdigest()
    assert take1["bytes"] == len(take1_bytes)
    assert storage.exists(f"{job_id}/{take1['rel_path']}")

    take2_bytes = b"\x00\x00\x00\x14ftypqt  " + b"take-two-payload" * 24
    src_take2 = tmp_path / "incoming_take2.mov"
    src_take2.write_bytes(take2_bytes)
    take2 = add_take(job_id, "take2.mov", str(src_take2), storage=storage)
    assert take2["take_id"] == "t2"
    assert take2["storage_ref"].startswith(f"local://{job_id}/raw/")
    assert take2["sha256"] == hashlib.sha256(take2_bytes).hexdigest()
    assert take2["bytes"] == len(take2_bytes)

    loaded = load_job(job_id, storage=storage)
    assert [t["take_id"] for t in loaded["takes"]] == ["t1", "t2"]
    assert len(list_jobs(storage=storage)) == 1

    with pytest.raises(ValueError, match="^UNSUPPORTED_RAW_FORMAT$"):
        add_take(job_id, "take3.mkv", b"nope", storage=storage)
    with pytest.raises(ValueError, match="^UNSUPPORTED_RAW_FORMAT$"):
        add_take(job_id, "notes.txt", b"nope", storage=storage)


def test_edl_revision_bumps_and_invalidates_approval(tmp_path: Path) -> None:
    storage = LocalMontageStorage(str(tmp_path))
    job = create_job("EDL versioning test", storage=storage)
    job_id = job["job_id"]

    edl_v1 = {
        "edl_version": 1,
        "aspect_outputs": ["9:16"],
        "clips": [{"clip_id": "c1", "take_id": "t1", "in_sec": 0.0, "out_sec": 2.5}],
        "dropped": [],
        "captions": [{"word": "ازيكم", "take_id": "t1", "src_start": 0.2, "src_end": 0.6}],
    }
    after_v1 = save_edl_version(job_id, edl_v1, storage=storage)
    assert after_v1["edl_revision"] == 1
    assert after_v1["approved_edl_revision"] is None

    edl_path = Path(storage.get_local_path(f"{job_id}/edl/edl.json"))
    assert stat.S_IMODE(edl_path.stat().st_mode) == 0o600
    v1_raw_bytes = edl_path.read_bytes()
    assert load_edl(job_id, storage=storage) == edl_v1

    proxy_meta = storage.put_bytes(f"{job_id}/proxy/proxy_9x16.mp4", b"proxy-v1")
    after_proxy = record_proxy_rendered(
        job_id,
        proxy_edl_revision=1,
        files={
            "9:16": {
                "rel_path": "proxy/proxy_9x16.mp4",
                "storage_ref": proxy_meta["storage_ref"],
                "sha256": proxy_meta["sha256"],
                "bytes": proxy_meta["bytes"],
            }
        },
        storage=storage,
    )
    assert after_proxy["proxy_edl_revision"] == 1

    approved = approve_proxy(job_id, reviewer="mohamed", notes="looks good", storage=storage)
    assert approved["approved_edl_revision"] == 1
    assert approved["proxy_approval"]["reviewer"] == "mohamed"

    # Saving semantically identical EDL keeps revision and approval intact.
    same_v1 = {
        "captions": [{"src_end": 0.6, "src_start": 0.2, "take_id": "t1", "word": "ازيكم"}],
        "dropped": [],
        "clips": [{"out_sec": 2.5, "in_sec": 0.0, "take_id": "t1", "clip_id": "c1"}],
        "aspect_outputs": ["9:16"],
        "edl_version": 1,
    }
    unchanged = save_edl_version(job_id, same_v1, storage=storage)
    assert unchanged["edl_revision"] == 1
    assert unchanged["approved_edl_revision"] == 1

    edl_v2 = {
        **edl_v1,
        "clips": [{"clip_id": "c1", "take_id": "t1", "in_sec": 0.1, "out_sec": 2.2}],
    }
    after_v2 = save_edl_version(job_id, edl_v2, storage=storage)
    assert after_v2["edl_revision"] == 2
    assert after_v2["approved_edl_revision"] is None
    assert after_v2["proxy_approval"] is None
    assert after_v2["proxy_edl_revision"] == 1

    hist_v1_path = Path(storage.get_local_path(f"{job_id}/edl/history/edl_v1.json"))
    assert hist_v1_path.exists()
    assert hist_v1_path.read_bytes() == v1_raw_bytes
    assert json.loads(hist_v1_path.read_text(encoding="utf-8")) == edl_v1
    assert stat.S_IMODE(hist_v1_path.stat().st_mode) == 0o600

    with pytest.raises(ValueError, match="PROXY_STALE_OR_MISSING"):
        approve_proxy(job_id, reviewer="mohamed", storage=storage)


def test_path_traversal_rejected(tmp_path: Path) -> None:
    root = tmp_path / "montage_root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("do-not-read", encoding="utf-8")

    storage = LocalMontageStorage(str(root))
    job = create_job("Traversal checks", storage=storage)
    job_id = job["job_id"]

    for bad_name in ("../evil.mp4", "..\\evil.mp4", "sub/evil.mp4", "/etc/passwd", "..", "."):
        with pytest.raises(ValueError):
            add_take(job_id, bad_name, b"data", storage=storage)

    for bad_job_id in ("../etc", "mt_short", "mt_ZZZZZZZZZZZZ", "mt_0123456789ab/..", "reel_0123456789ab"):
        with pytest.raises(ValueError):
            load_job(bad_job_id, storage=storage)
        with pytest.raises(ValueError):
            save_job(bad_job_id, {"job_id": bad_job_id}, storage=storage)
        with pytest.raises(ValueError):
            delete_job(bad_job_id, storage=storage)

    for bad_rel in ("../outside/secret.txt", "/etc/passwd", " /etc/passwd", "\t/etc/passwd", "a/../../outside/secret.txt", "a\x00b", "a\\b"):
        with pytest.raises(ValueError):
            storage.get_local_path(bad_rel)
        with pytest.raises(ValueError):
            storage.put_bytes(bad_rel, b"x")

    with pytest.raises(ValueError):
        storage.delete_prefix("")

    # Symlink inside root escaping outside must also be rejected via realpath check.
    link_path = root / job_id / "escape_link"
    os.symlink(str(secret), str(link_path))
    with pytest.raises(ValueError):
        storage.get_local_path(f"{job_id}/escape_link")
    with pytest.raises(ValueError):
        storage.exists(f"{job_id}/escape_link")

    # Escaping storage_ref rejected via helper.
    with pytest.raises(ValueError):
        montage_store.resolve_storage_ref(f"local://{job_id}/../../outside/secret.txt", storage=storage)
    with pytest.raises(ValueError):
        montage_store.resolve_storage_ref("local:// /etc/passwd", storage=storage)
    with pytest.raises(ValueError):
        montage_store.resolve_storage_ref("s3://bucket/key.mp4", storage=storage)


def test_record_proxy_rendered_clears_prior_approval(tmp_path: Path) -> None:
    storage = LocalMontageStorage(str(tmp_path))
    job = create_job("Proxy re-render invalidation", storage=storage)
    job_id = job["job_id"]
    save_edl_version(job_id, {"edl_version": 1, "clips": []}, storage=storage)

    v1_meta = storage.put_bytes(f"{job_id}/proxy/proxy_9x16.mp4", b"proxy-v1-a")
    record_proxy_rendered(
        job_id,
        proxy_edl_revision=1,
        files={
            "9:16": {
                "rel_path": "proxy/proxy_9x16.mp4",
                "storage_ref": v1_meta["storage_ref"],
                "sha256": v1_meta["sha256"],
                "bytes": v1_meta["bytes"],
            }
        },
        storage=storage,
    )
    approved = approve_proxy(job_id, reviewer="mohamed", notes="ok", storage=storage)
    assert approved["approved_edl_revision"] == 1
    assert approved["proxy_approval"] is not None

    v2_meta = storage.put_bytes(f"{job_id}/proxy/proxy_9x16.mp4", b"proxy-v1-rerender")
    rerendered = record_proxy_rendered(
        job_id,
        proxy_edl_revision=1,
        files={
            "9:16": {
                "rel_path": "proxy/proxy_9x16.mp4",
                "storage_ref": v2_meta["storage_ref"],
                "sha256": v2_meta["sha256"],
                "bytes": v2_meta["bytes"],
            }
        },
        storage=storage,
    )
    assert rerendered["proxy_edl_revision"] == 1
    assert rerendered["approved_edl_revision"] is None
    assert rerendered["proxy_approval"] is None


def test_approve_proxy_checks_file_existence_and_review_and_delete(tmp_path: Path) -> None:
    storage = LocalMontageStorage(str(tmp_path))
    job = create_job("Lifecycle checks", storage=storage)
    job_id = job["job_id"]
    save_edl_version(job_id, {"edl_version": 1, "clips": []}, storage=storage)

    record_proxy_rendered(
        job_id,
        proxy_edl_revision=1,
        files={"9:16": {"rel_path": "proxy/missing.mp4", "storage_ref": f"local://{job_id}/proxy/missing.mp4"}},
        storage=storage,
    )
    with pytest.raises(ValueError, match="PROXY_FILES_MISSING"):
        approve_proxy(job_id, reviewer="mohamed", storage=storage)

    reviewed = record_human_review(
        job_id,
        publish_ready=True,
        reviewer="mohamed",
        notes="ready internally",
        storage=storage,
    )
    assert reviewed["review"]["publish_ready"] is True
    assert reviewed["review"]["reviewer"] == "mohamed"
    assert reviewed["status"] != "published"
    review_path = Path(storage.get_local_path(f"{job_id}/output/review.json"))
    assert review_path.exists()
    assert stat.S_IMODE(review_path.stat().st_mode) == 0o600
    assert json.loads(review_path.read_text(encoding="utf-8"))["publish_ready"] is True

    assert delete_job(job_id, storage=storage) is True
    assert delete_job(job_id, storage=storage) is False
    with pytest.raises(FileNotFoundError):
        load_job(job_id, storage=storage)
