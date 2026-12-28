"""Pluggable storage and job/EDL state store for the separate /montage lane.

All raw takes, analysis artifacts, EDLs, proxies, finals, and review records live
under MONTAGE_STORAGE_ROOT (default /media/data/montage), isolated from /reels
and data/reels/. Writes are atomic (tmp + os.replace) and JSON files use 0600.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Protocol, runtime_checkable
from urllib.parse import quote

DEFAULT_MONTAGE_ROOT = os.environ.get("MONTAGE_STORAGE_ROOT", "/media/data/montage")
ALLOWED_RAW_EXTS: tuple[str, ...] = (".mp4", ".mov")

_JOB_ID_RE = re.compile(r"^mt_[0-9a-f]{12}$")
_LOCK = threading.RLock()
_CHUNK_BYTES = 1024 * 1024
_JSON_MODE = 0o600
_LOCAL_SCHEME = "local://"


@runtime_checkable
class MontageStorage(Protocol):
    def put_bytes(self, rel_path: str, data: bytes, *, mode: int | None = None) -> dict[str, Any]: ...
    def put_file(self, rel_path: str, src_path: str, *, mode: int | None = None) -> dict[str, Any]: ...
    def get_local_path(self, rel_path: str) -> str: ...
    def get_stream_url(self, rel_path: str) -> str: ...
    def exists(self, rel_path: str) -> bool: ...
    def list_files(self, prefix: str = "") -> list[str]: ...
    def delete_prefix(self, prefix: str) -> int: ...


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")


def validate_job_id(job_id: str) -> str:
    if not isinstance(job_id, str) or not _JOB_ID_RE.match(job_id):
        raise ValueError("INVALID_JOB_ID")
    return job_id


def _normalize_rel_path(rel_path: str, *, allow_empty: bool = False) -> str:
    if not isinstance(rel_path, str):
        raise ValueError("INVALID_PATH")
    if "\x00" in rel_path or "\\" in rel_path:
        raise ValueError("INVALID_PATH")
    raw = rel_path.strip()
    if not raw:
        if allow_empty:
            return ""
        raise ValueError("INVALID_PATH")
    if os.path.isabs(raw) or raw.startswith("/"):
        raise ValueError("INVALID_PATH")
    parts: list[str] = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError("PATH_TRAVERSAL")
        parts.append(part)
    if not parts:
        if allow_empty:
            return ""
        raise ValueError("INVALID_PATH")
    return "/".join(parts)


def _validate_raw_filename(filename: str) -> tuple[str, str]:
    if not isinstance(filename, str) or not filename or "\x00" in filename:
        raise ValueError("INVALID_FILENAME")
    if "/" in filename or "\\" in filename or filename in (".", ".."):
        raise ValueError("INVALID_FILENAME")
    if os.path.basename(filename) != filename:
        raise ValueError("INVALID_FILENAME")
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_RAW_EXTS:
        raise ValueError("UNSUPPORTED_RAW_FORMAT")
    return filename, ext


def _is_temp_artifact(name: str) -> bool:
    return name.startswith(".") and name.endswith(".tmp")


class LocalMontageStorage:
    """Filesystem-backed MontageStorage rooted at root_dir."""

    def __init__(self, root_dir: str) -> None:
        self.root_dir = str(root_dir)

    def _root_real(self) -> str:
        return os.path.realpath(self.root_dir)

    def _resolve(self, rel_path: str, *, allow_root: bool = False) -> tuple[str, str]:
        norm = _normalize_rel_path(rel_path, allow_empty=allow_root)
        root_real = self._root_real()
        candidate = root_real if not norm else os.path.join(root_real, *norm.split("/"))
        target_real = os.path.realpath(candidate)
        if target_real != root_real and os.path.commonpath([root_real, target_real]) != root_real:
            raise ValueError("PATH_TRAVERSAL")
        if not allow_root and target_real == root_real:
            raise ValueError("INVALID_PATH")
        return norm, target_real

    def _write_atomic(
        self,
        rel_path: str,
        write_fn: Any,
        *,
        mode: int | None = None,
    ) -> dict[str, Any]:
        norm, dest = self._resolve(rel_path)
        parent = os.path.dirname(dest)
        os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            dir=parent,
            prefix=f".{os.path.basename(dest)}.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "wb") as f:
                sha256, size = write_fn(f)
                f.flush()
                os.fsync(f.fileno())
            if mode is not None:
                os.chmod(tmp_path, mode)
            os.replace(tmp_path, dest)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        return {
            "rel_path": norm,
            "storage_ref": f"{_LOCAL_SCHEME}{norm}",
            "sha256": sha256,
            "bytes": size,
        }

    def put_bytes(self, rel_path: str, data: bytes, *, mode: int | None = None) -> dict[str, Any]:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("data must be bytes-like")
        raw = bytes(data)

        def _writer(f: Any) -> tuple[str, int]:
            f.write(raw)
            return hashlib.sha256(raw).hexdigest(), len(raw)

        return self._write_atomic(rel_path, _writer, mode=mode)

    def put_file(self, rel_path: str, src_path: str, *, mode: int | None = None) -> dict[str, Any]:
        def _writer(dst: Any) -> tuple[str, int]:
            digest = hashlib.sha256()
            total = 0
            with open(src_path, "rb") as src:
                while True:
                    chunk = src.read(_CHUNK_BYTES)
                    if not chunk:
                        break
                    dst.write(chunk)
                    digest.update(chunk)
                    total += len(chunk)
            return digest.hexdigest(), total

        return self._write_atomic(rel_path, _writer, mode=mode)

    def get_local_path(self, rel_path: str) -> str:
        _, target_real = self._resolve(rel_path)
        return target_real

    def get_stream_url(self, rel_path: str) -> str:
        norm, _ = self._resolve(rel_path)
        parts = norm.split("/", 1)
        if len(parts) == 2 and _JOB_ID_RE.match(parts[0]):
            quoted = "/".join(quote(seg, safe="") for seg in parts[1].split("/"))
            return f"/montage/api/jobs/{parts[0]}/files/{quoted}"
        quoted_all = "/".join(quote(seg, safe="") for seg in norm.split("/"))
        return f"/montage/api/files/{quoted_all}"

    def exists(self, rel_path: str) -> bool:
        _, target_real = self._resolve(rel_path)
        return os.path.exists(target_real)

    def list_files(self, prefix: str = "") -> list[str]:
        norm, target_real = self._resolve(prefix, allow_root=True)
        if not os.path.exists(target_real):
            return []
        root_real = self._root_real()
        if os.path.isfile(target_real):
            return [norm]
        results: list[str] = []
        for dirpath, dirnames, filenames in os.walk(target_real, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not os.path.islink(os.path.join(dirpath, d)))
            for fname in sorted(filenames):
                if _is_temp_artifact(fname):
                    continue
                full = os.path.join(dirpath, fname)
                if os.path.islink(full):
                    continue
                rel = os.path.relpath(full, root_real).replace(os.sep, "/")
                results.append(rel)
        return sorted(results)

    def delete_prefix(self, prefix: str) -> int:
        _, target_real = self._resolve(prefix, allow_root=False)
        if not os.path.exists(target_real):
            return 0
        if os.path.isfile(target_real):
            os.unlink(target_real)
            return 1
        count = 0
        for _, _, filenames in os.walk(target_real, followlinks=False):
            count += len(filenames)
        shutil.rmtree(target_real)
        return count


def _resolve_storage(storage: MontageStorage | None) -> MontageStorage:
    return storage if storage is not None else LocalMontageStorage(DEFAULT_MONTAGE_ROOT)


def resolve_storage_ref(storage_ref: str, *, storage: MontageStorage | None = None) -> str:
    """Validate a local://<rel_path> ref and return its contained local path."""
    if not isinstance(storage_ref, str) or not storage_ref.startswith(_LOCAL_SCHEME):
        raise ValueError("INVALID_STORAGE_REF")
    rel_key = storage_ref[len(_LOCAL_SCHEME):]
    return _resolve_storage(storage).get_local_path(rel_key)


def _storage_key_for_job_ref(job_id: str, ref: Any) -> str:
    if isinstance(ref, dict):
        if "storage_ref" in ref and ref["storage_ref"]:
            raw = ref["storage_ref"]
        elif "rel_path" in ref and ref["rel_path"]:
            raw = ref["rel_path"]
        else:
            raise ValueError("INVALID_FILE_REF")
    elif isinstance(ref, str):
        raw = ref
    else:
        raise ValueError("INVALID_FILE_REF")

    if not isinstance(raw, str) or not raw:
        raise ValueError("INVALID_FILE_REF")
    if "://" in raw:
        if not raw.startswith(_LOCAL_SCHEME):
            raise ValueError("INVALID_STORAGE_REF")
        key = _normalize_rel_path(raw[len(_LOCAL_SCHEME):])
        if not key.startswith(f"{job_id}/"):
            raise ValueError("PATH_TRAVERSAL")
        return key
    norm = _normalize_rel_path(raw)
    if norm.startswith(f"{job_id}/"):
        return norm
    return f"{job_id}/{norm}"


def _job_json_key(job_id: str) -> str:
    return f"{job_id}/job.json"


def _edl_json_key(job_id: str) -> str:
    return f"{job_id}/edl/edl.json"


def _read_json_file(storage: MontageStorage, key: str) -> Any:
    with open(storage.get_local_path(key), "r", encoding="utf-8") as f:
        return json.load(f)


def _write_job_unlocked(storage: MontageStorage, job_id: str, doc: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise TypeError("job doc must be a dict")
    if doc.get("job_id") not in (None, job_id):
        raise ValueError("JOB_ID_MISMATCH")
    doc["job_id"] = job_id
    doc["updated_at"] = _now_iso()
    storage.put_bytes(_job_json_key(job_id), _canonical_json_bytes(doc), mode=_JSON_MODE)
    return doc


def _load_job_unlocked(storage: MontageStorage, job_id: str) -> dict[str, Any]:
    key = _job_json_key(job_id)
    if not storage.exists(key):
        raise FileNotFoundError(f"MONTAGE_JOB_NOT_FOUND: {job_id}")
    return _read_json_file(storage, key)


def create_job(
    title: str,
    *,
    channel_id: str | None = None,
    storage: MontageStorage | None = None,
) -> dict[str, Any]:
    store = _resolve_storage(storage)
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("TITLE_REQUIRED")
    now = _now_iso()
    with _LOCK:
        job_id = f"mt_{secrets.token_hex(6)}"
        while store.exists(_job_json_key(job_id)):
            job_id = f"mt_{secrets.token_hex(6)}"
        doc: dict[str, Any] = {
            "job_id": job_id,
            "title": clean_title,
            "channel_id": channel_id,
            "status": "created",
            "created_at": now,
            "updated_at": now,
            "takes": [],
            "warnings": [],
            "analysis": None,
            "edl_revision": 0,
            "edl_sha256": None,
            "proxy_edl_revision": None,
            "proxy_files": {},
            "approved_edl_revision": None,
            "proxy_approval": None,
            "final_files": {},
            "metrics": None,
            "review": None,
        }
        return _write_job_unlocked(store, job_id, doc)


def load_job(job_id: str, *, storage: MontageStorage | None = None) -> dict[str, Any]:
    validate_job_id(job_id)
    store = _resolve_storage(storage)
    with _LOCK:
        return _load_job_unlocked(store, job_id)


def save_job(
    job_id: str,
    doc: dict[str, Any],
    *,
    storage: MontageStorage | None = None,
) -> dict[str, Any]:
    validate_job_id(job_id)
    store = _resolve_storage(storage)
    with _LOCK:
        return _write_job_unlocked(store, job_id, dict(doc))


def update_job(
    job_id: str,
    updater: Callable[[dict[str, Any]], dict[str, Any] | None],
    *,
    storage: MontageStorage | None = None,
) -> dict[str, Any]:
    """Atomically load, transform, and save job.json under the store lock."""
    validate_job_id(job_id)
    store = _resolve_storage(storage)
    with _LOCK:
        doc = _load_job_unlocked(store, job_id)
        updated = updater(doc)
        return _write_job_unlocked(store, job_id, doc if updated is None else updated)


def list_jobs(storage: MontageStorage | None = None) -> list[dict[str, Any]]:
    store = _resolve_storage(storage)
    with _LOCK:
        job_ids: list[str] = []
        if isinstance(store, LocalMontageStorage):
            root_real = store._root_real()
            if os.path.isdir(root_real):
                for entry in sorted(os.listdir(root_real)):
                    if _JOB_ID_RE.match(entry) and store.exists(_job_json_key(entry)):
                        job_ids.append(entry)
        else:
            seen: set[str] = set()
            for rel in store.list_files(""):
                parts = rel.split("/", 1)
                if len(parts) == 2 and parts[1] == "job.json" and _JOB_ID_RE.match(parts[0]):
                    if parts[0] not in seen:
                        seen.add(parts[0])
                        job_ids.append(parts[0])
        jobs = [_load_job_unlocked(store, jid) for jid in job_ids]
        jobs.sort(key=lambda j: (j.get("updated_at") or "", j.get("job_id") or ""), reverse=True)
        return jobs


def delete_job(job_id: str, storage: MontageStorage | None = None) -> bool:
    validate_job_id(job_id)
    store = _resolve_storage(storage)
    with _LOCK:
        return store.delete_prefix(job_id) > 0


def add_take(
    job_id: str,
    filename: str,
    src_path_or_bytes: str | bytes,
    *,
    storage: MontageStorage | None = None,
) -> dict[str, Any]:
    validate_job_id(job_id)
    clean_name, ext = _validate_raw_filename(filename)
    store = _resolve_storage(storage)
    with _LOCK:
        doc = _load_job_unlocked(store, job_id)
        takes = list(doc.get("takes") or [])
        next_num = max(
            (
                int(t["take_id"][1:])
                for t in takes
                if isinstance(t.get("take_id"), str)
                and t["take_id"].startswith("t")
                and t["take_id"][1:].isdigit()
            ),
            default=0,
        ) + 1
        take_id = f"t{next_num}"
        job_rel = f"raw/{take_id}{ext}"
        storage_key = f"{job_id}/{job_rel}"
        if isinstance(src_path_or_bytes, (bytes, bytearray, memoryview)):
            stored = store.put_bytes(storage_key, bytes(src_path_or_bytes))
        elif isinstance(src_path_or_bytes, str):
            stored = store.put_file(storage_key, src_path_or_bytes)
        else:
            raise TypeError("src_path_or_bytes must be a file path str or bytes")
        take_entry: dict[str, Any] = {
            "take_id": take_id,
            "filename": clean_name,
            "ext": ext,
            "rel_path": job_rel,
            "storage_ref": stored["storage_ref"],
            "sha256": stored["sha256"],
            "bytes": stored["bytes"],
            "added_at": _now_iso(),
        }
        takes.append(take_entry)
        doc["takes"] = takes
        _write_job_unlocked(store, job_id, doc)
        return take_entry


def load_edl(job_id: str, storage: MontageStorage | None = None) -> dict[str, Any] | None:
    validate_job_id(job_id)
    store = _resolve_storage(storage)
    with _LOCK:
        key = _edl_json_key(job_id)
        if not store.exists(key):
            return None
        return _read_json_file(store, key)


def save_edl_version(
    job_id: str,
    edl: dict[str, Any],
    *,
    storage: MontageStorage | None = None,
) -> dict[str, Any]:
    validate_job_id(job_id)
    if not isinstance(edl, dict):
        raise TypeError("edl must be a dict")
    store = _resolve_storage(storage)
    new_bytes = _canonical_json_bytes(edl)
    new_sha = hashlib.sha256(new_bytes).hexdigest()
    with _LOCK:
        doc = _load_job_unlocked(store, job_id)
        edl_key = _edl_json_key(job_id)
        prev_rev = int(doc.get("edl_revision") or 0)
        if store.exists(edl_key):
            with open(store.get_local_path(edl_key), "rb") as f:
                prev_bytes = f.read()
            try:
                prev_canonical_sha = hashlib.sha256(
                    _canonical_json_bytes(json.loads(prev_bytes.decode("utf-8")))
                ).hexdigest()
            except (UnicodeDecodeError, json.JSONDecodeError):
                prev_canonical_sha = None
            if prev_canonical_sha == new_sha:
                return doc
            archive_rev = prev_rev if prev_rev >= 1 else 1
            store.put_bytes(
                f"{job_id}/edl/history/edl_v{archive_rev}.json",
                prev_bytes,
                mode=_JSON_MODE,
            )

        store.put_bytes(edl_key, new_bytes, mode=_JSON_MODE)
        doc["edl_revision"] = prev_rev + 1
        doc["edl_sha256"] = new_sha
        doc["approved_edl_revision"] = None
        doc["proxy_approval"] = None
        return _write_job_unlocked(store, job_id, doc)


def record_proxy_rendered(
    job_id: str,
    *,
    proxy_edl_revision: int,
    files: dict[str, Any],
    status: str | None = None,
    metrics: dict[str, Any] | None = None,
    storage: MontageStorage | None = None,
) -> dict[str, Any]:
    validate_job_id(job_id)
    if isinstance(proxy_edl_revision, bool) or not isinstance(proxy_edl_revision, int) or proxy_edl_revision < 1:
        raise ValueError("INVALID_PROXY_EDL_REVISION")
    if not isinstance(files, dict) or not files:
        raise ValueError("PROXY_FILES_REQUIRED")
    store = _resolve_storage(storage)
    with _LOCK:
        doc = _load_job_unlocked(store, job_id)
        doc["proxy_edl_revision"] = proxy_edl_revision
        doc["proxy_files"] = dict(files)
        doc["approved_edl_revision"] = None
        doc["proxy_approval"] = None
        if status is not None:
            doc["status"] = status
        if metrics is not None:
            existing_metrics = doc.get("metrics") if isinstance(doc.get("metrics"), dict) else {}
            merged_metrics = dict(existing_metrics)
            merged_metrics["proxy"] = metrics
            doc["metrics"] = merged_metrics
        return _write_job_unlocked(store, job_id, doc)


def approve_proxy(
    job_id: str,
    *,
    reviewer: str,
    notes: str = "",
    storage: MontageStorage | None = None,
) -> dict[str, Any]:
    validate_job_id(job_id)
    clean_reviewer = (reviewer or "").strip()
    if not clean_reviewer:
        raise ValueError("REVIEWER_REQUIRED")
    store = _resolve_storage(storage)
    with _LOCK:
        doc = _load_job_unlocked(store, job_id)
        edl_rev = doc.get("edl_revision") or 0
        proxy_rev = doc.get("proxy_edl_revision")
        if (
            isinstance(proxy_rev, bool)
            or not isinstance(proxy_rev, int)
            or edl_rev < 1
            or proxy_rev != edl_rev
        ):
            raise ValueError("PROXY_STALE_OR_MISSING")
        proxy_files = doc.get("proxy_files") or {}
        if not isinstance(proxy_files, dict) or not proxy_files:
            raise ValueError("PROXY_STALE_OR_MISSING")
        for ref in proxy_files.values():
            key = _storage_key_for_job_ref(job_id, ref)
            store.get_local_path(key)
            if not store.exists(key):
                raise ValueError("PROXY_FILES_MISSING")
        doc["approved_edl_revision"] = edl_rev
        doc["proxy_approval"] = {
            "edl_revision": edl_rev,
            "reviewer": clean_reviewer,
            "notes": notes,
            "approved_at": _now_iso(),
        }
        return _write_job_unlocked(store, job_id, doc)


def record_human_review(
    job_id: str,
    *,
    publish_ready: bool,
    reviewer: str,
    notes: str = "",
    storage: MontageStorage | None = None,
) -> dict[str, Any]:
    validate_job_id(job_id)
    if not isinstance(publish_ready, bool):
        raise TypeError("publish_ready must be a bool")
    clean_reviewer = (reviewer or "").strip()
    if not clean_reviewer:
        raise ValueError("REVIEWER_REQUIRED")
    store = _resolve_storage(storage)
    review = {
        "publish_ready": publish_ready,
        "reviewer": clean_reviewer,
        "notes": notes,
        "reviewed_at": _now_iso(),
    }
    with _LOCK:
        doc = _load_job_unlocked(store, job_id)
        store.put_bytes(
            f"{job_id}/output/review.json",
            _canonical_json_bytes(review),
            mode=_JSON_MODE,
        )
        doc["review"] = review
        return _write_job_unlocked(store, job_id, doc)
