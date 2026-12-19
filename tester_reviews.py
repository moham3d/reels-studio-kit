"""Append-only per-reel, per-version tester reviews and recommendations store.

Survives post-publish cleanup (kept in data/reels/<slug>/tester_reviews.json).
Every entry is bound to the exact version judged (render_job_id, plan_hash,
file_hash, timestamp). Unknown version bindings are saved and flagged with
REVIEW_VERSION_UNKNOWN rather than dropped or misattributed.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REELS_DIR = os.path.join(BASE_DIR, "data", "reels")
DEFAULT_VIEDIT_DIR = os.path.join(BASE_DIR, "data", "viedit_projects")
REVIEWS_FILENAME = "tester_reviews.json"

VALID_VERDICTS = ("ok", "needs_changes", "fix_first", "publishable", "do_not_publish")
VALID_REC_STATUSES = ("open", "applied", "rejected")
VALID_SEVERITIES = ("critical", "high", "medium", "low", "info")

_LOCK = threading.Lock()


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_file(path: str) -> str:
    if not path or not os.path.isfile(path):
        return ""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()[:16]
    except OSError:
        return ""


def _reviews_path(reel_id: str, reels_dir: Optional[str] = None) -> str:
    root = reels_dir or DEFAULT_REELS_DIR
    return os.path.join(root, reel_id, REVIEWS_FILENAME)


def _read_store(path: str) -> Dict[str, Any]:
    if not os.path.isfile(path):
        return {"reel_id": os.path.basename(os.path.dirname(path)), "entries": [], "known_versions": []}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            data.setdefault("known_versions", [])
            return data
    except Exception:
        pass
    return {"reel_id": os.path.basename(os.path.dirname(path)), "entries": [], "known_versions": []}


def _write_store(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def compute_reel_version(
    reel_id: str,
    *,
    reels_dir: Optional[str] = None,
    viedit_dir: Optional[str] = None,
) -> Dict[str, str]:
    """Compute the current version binding (render_job_id, plan_hash, file_hash, timestamp)."""
    rroot = reels_dir or DEFAULT_REELS_DIR
    vroot = viedit_dir or DEFAULT_VIEDIT_DIR
    rdir = os.path.join(rroot, reel_id)
    meta_path = os.path.join(rdir, "metadata.json")
    meta: Dict[str, Any] = {}
    if os.path.isfile(meta_path):
        try:
            meta = json.load(open(meta_path, "r", encoding="utf-8"))
        except Exception:
            meta = {}

    render_job = meta.get("render_job") if isinstance(meta.get("render_job"), dict) else {}
    render_job_id = str(render_job.get("job_id") or "")

    plan_path = os.path.join(rdir, "motion_plan.json")
    if not os.path.isfile(plan_path):
        alt = os.path.join(vroot, reel_id, "work", "edit_plan.json")
        if os.path.isfile(alt):
            plan_path = alt
    plan_hash = _sha256_file(plan_path)
    file_hash = _sha256_file(os.path.join(rdir, "final.mp4"))

    return {
        "render_job_id": render_job_id,
        "plan_hash": plan_hash,
        "file_hash": file_hash,
        "timestamp": _now_iso(),
    }


def _record_known_version(store: Dict[str, Any], ver: Dict[str, str]) -> None:
    if not any((ver.get("render_job_id"), ver.get("plan_hash"), ver.get("file_hash"))):
        return
    known = store.setdefault("known_versions", [])
    key = (ver.get("render_job_id") or "", ver.get("plan_hash") or "", ver.get("file_hash") or "")
    for item in known:
        if (item.get("render_job_id") or "", item.get("plan_hash") or "", item.get("file_hash") or "") == key:
            return
    known.append(dict(ver))


def _version_is_known(store: Dict[str, Any], current_ver: Dict[str, str], req_ver: Dict[str, str]) -> bool:
    """Return True if requested version tokens match current version or any historically recorded version."""
    candidates = [current_ver] + list(store.get("known_versions") or [])
    req_job = str(req_ver.get("render_job_id") or "").strip()
    req_plan = str(req_ver.get("plan_hash") or "").strip()
    req_file = str(req_ver.get("file_hash") or "").strip()
    if not (req_job or req_plan or req_file):
        return True
    for cand in candidates:
        if req_job and cand.get("render_job_id") == req_job:
            return True
        if req_plan and cand.get("plan_hash") == req_plan:
            return True
        if req_file and cand.get("file_hash") == req_file:
            return True
    return False


def _normalize_recommendations(raw_recs: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_recs, list):
        return []
    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw_recs):
        if isinstance(item, str):
            text = item.strip()
            if not text:
                continue
            out.append({
                "index": idx,
                "severity": "medium",
                "time_range": "",
                "recommendation": text,
                "status": "open",
                "decided_by": "",
                "decided_at": "",
            })
        elif isinstance(item, dict):
            text = str(item.get("recommendation") or item.get("text") or "").strip()
            if not text:
                continue
            sev = str(item.get("severity") or "medium").strip().lower()
            if sev not in VALID_SEVERITIES:
                sev = "medium"
            st = str(item.get("status") or "open").strip().lower()
            if st not in VALID_REC_STATUSES:
                st = "open"
            out.append({
                "index": idx,
                "severity": sev,
                "time_range": str(item.get("time_range") or item.get("beat") or "").strip(),
                "recommendation": text,
                "status": st,
                "decided_by": str(item.get("decided_by") or "").strip(),
                "decided_at": str(item.get("decided_at") or "").strip(),
            })
    return out


def save_tester_review(
    reel_id: str,
    entry: Dict[str, Any],
    *,
    reels_dir: Optional[str] = None,
    viedit_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Append a tester review entry for reel_id. Never silently overwrites prior entries."""
    if not isinstance(entry, dict):
        raise ValueError("Tester review entry must be a JSON object.")
    verdict = str(entry.get("verdict") or "needs_changes").strip().lower()
    if verdict not in VALID_VERDICTS:
        raise ValueError(f"Invalid verdict {verdict!r}. Allowed: {', '.join(VALID_VERDICTS)}.")
    tester = str(entry.get("tester") or "unknown").strip()[:64] or "unknown"
    score_raw = entry.get("score")
    score: Optional[float] = None
    if score_raw is not None and score_raw != "":
        score = round(float(score_raw), 2)

    current_ver = compute_reel_version(reel_id, reels_dir=reels_dir, viedit_dir=viedit_dir)
    raw_ver = entry.get("version") if isinstance(entry.get("version"), dict) else {}
    has_explicit_ver = any(str(raw_ver.get(k) or "").strip() for k in ("render_job_id", "plan_hash", "file_hash"))

    path = _reviews_path(reel_id, reels_dir=reels_dir)
    with _LOCK:
        store = _read_store(path)
        _record_known_version(store, current_ver)

        warnings: List[str] = []
        if has_explicit_ver:
            bound_ver = {
                "render_job_id": str(raw_ver.get("render_job_id") or "").strip(),
                "plan_hash": str(raw_ver.get("plan_hash") or "").strip(),
                "file_hash": str(raw_ver.get("file_hash") or "").strip(),
                "timestamp": str(raw_ver.get("timestamp") or current_ver["timestamp"]),
            }
            if not _version_is_known(store, current_ver, bound_ver):
                warnings.append("REVIEW_VERSION_UNKNOWN")
        else:
            bound_ver = dict(current_ver)

        review_id = f"rev_{uuid.uuid4().hex[:12]}"
        record: Dict[str, Any] = {
            "review_id": review_id,
            "reel_id": reel_id,
            "tester": tester,
            "verdict": verdict,
            "score": score,
            "notes": str(entry.get("notes") or entry.get("review") or entry.get("summary") or "").strip(),
            "recommendations": _normalize_recommendations(entry.get("recommendations")),
            "evidence": [str(x).strip() for x in (entry.get("evidence") or []) if str(x).strip()],
            "warnings": list(entry.get("warnings") or []) + warnings,
            "version": bound_ver,
            "version_unknown": "REVIEW_VERSION_UNKNOWN" in warnings,
            "source": str(entry.get("source") or "manual").strip(),
            "revision_of": str(entry.get("revision_of") or "").strip() or None,
            "created_at": _now_iso(),
        }
        store["reel_id"] = reel_id
        store["entries"].append(record)
        _write_store(path, store)

    return record


def list_tester_reviews(
    reel_id: str,
    *,
    version: Optional[str] = None,
    verdict: Optional[str] = None,
    tester: Optional[str] = None,
    has_open_recommendations: Optional[bool] = None,
    reels_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """List tester review entries newest first with optional filters."""
    path = _reviews_path(reel_id, reels_dir=reels_dir)
    with _LOCK:
        store = _read_store(path)
    entries = list(reversed(store.get("entries") or []))
    if version:
        v = str(version).strip()
        entries = [
            e for e in entries
            if v in (
                (e.get("version") or {}).get("render_job_id", ""),
                (e.get("version") or {}).get("plan_hash", ""),
                (e.get("version") or {}).get("file_hash", ""),
            )
        ]
    if verdict:
        vd = str(verdict).strip().lower()
        entries = [e for e in entries if str(e.get("verdict") or "").lower() == vd]
    if tester:
        ts = str(tester).strip().lower()
        entries = [e for e in entries if str(e.get("tester") or "").lower() == ts]
    if has_open_recommendations is True:
        entries = [e for e in entries if any(r.get("status") == "open" for r in (e.get("recommendations") or []))]
    elif has_open_recommendations is False:
        entries = [e for e in entries if not any(r.get("status") == "open" for r in (e.get("recommendations") or []))]

    all_entries = store.get("entries") or []
    open_count = sum(
        1
        for e in all_entries
        for r in (e.get("recommendations") or [])
        if r.get("status") == "open"
    )
    latest = all_entries[-1] if all_entries else None
    return {
        "reel_id": reel_id,
        "count": len(entries),
        "total_count": len(all_entries),
        "open_recommendations_count": open_count,
        "latest_verdict": latest.get("verdict") if latest else "",
        "latest_score": latest.get("score") if latest else None,
        "reviews": entries,
    }


def update_recommendation_status(
    reel_id: str,
    review_id: str,
    item_index: int,
    status: str,
    *,
    decided_by: str = "",
    reels_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Update a recommendation's status (open|applied|rejected) without altering its text."""
    st = str(status or "").strip().lower()
    if st not in VALID_REC_STATUSES:
        raise ValueError(f"Invalid recommendation status {st!r}. Allowed: {', '.join(VALID_REC_STATUSES)}.")
    idx = int(item_index)
    path = _reviews_path(reel_id, reels_dir=reels_dir)
    with _LOCK:
        store = _read_store(path)
        target_entry = None
        for e in store.get("entries") or []:
            if e.get("review_id") == review_id:
                target_entry = e
                break
        if target_entry is None:
            raise FileNotFoundError(f"Review '{review_id}' not found for reel '{reel_id}'.")
        recs = target_entry.get("recommendations") or []
        if idx < 0 or idx >= len(recs):
            raise IndexError(f"Recommendation index {idx} out of range (0..{len(recs) - 1}).")
        recs[idx]["status"] = st
        recs[idx]["decided_by"] = str(decided_by or "").strip()[:64]
        recs[idx]["decided_at"] = _now_iso()
        _write_store(path, store)
        return dict(recs[idx])


def get_review_summary(reel_id: str, *, reels_dir: Optional[str] = None) -> Dict[str, Any]:
    """Fast summary for library list badges and publishable-queue ranking."""
    path = _reviews_path(reel_id, reels_dir=reels_dir)
    with _LOCK:
        store = _read_store(path)
    all_entries = store.get("entries") or []
    open_count = sum(
        1
        for e in all_entries
        for r in (e.get("recommendations") or [])
        if r.get("status") == "open"
    )
    latest = all_entries[-1] if all_entries else None
    return {
        "review_count": len(all_entries),
        "latest_verdict": latest.get("verdict") if latest else "",
        "latest_score": latest.get("score") if latest else None,
        "latest_tester": latest.get("tester") if latest else "",
        "open_recommendations_count": open_count,
    }
