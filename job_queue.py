"""Multi-lane background job queue for Viedit Render, Google Flow, Publish, and GPU tasks.

Maintains four independent FIFO lanes:
  - ``render``  (concurrency = 1): CPU/RAM-heavy Viedit video renders
  - ``flow``    (concurrency = 1): Chrome CDP 9223 Google Flow cover/post image generation
  - ``publish`` (concurrency = 1): Platform uploads
  - ``gpu``     (concurrency = REELS_GPU_CONCURRENCY, default 2): CUDA/VRAM workers
    (shared 1-slot Whisper/Cutout/Depth/LaMa/RIFE; exclusive all-slots Blender 3D)

Supports inspecting active/queued/recent jobs, deduplicating active (type, reel_id)
requests, and cancelling either queued or currently running jobs (including
terminating active render subprocesses).
"""

import asyncio
from contextlib import asynccontextmanager
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
QUEUE_PATH = os.path.abspath(
    os.environ.get("REELS_QUEUE_PATH") or os.path.join(BASE_DIR, "data", "queue.json")
)
MAX_RECENT = 25
GPU_CONCURRENCY = max(1, int(os.environ.get("REELS_GPU_CONCURRENCY", "2")))


class _GpuVramPool:
    """Thread-safe GPU VRAM slot pool with shared (1-slot) and exclusive (all-slots) modes."""

    def __init__(self, max_slots: int) -> None:
        self._max_slots = max(1, int(max_slots))
        self._in_use = 0
        self._exclusive_waiting = 0
        self._mu = threading.Lock()
        self._cond = threading.Condition(self._mu)

    @property
    def max_slots(self) -> int:
        return self._max_slots

    def in_use(self) -> int:
        with self._mu:
            return self._in_use

    def locked(self) -> bool:
        with self._mu:
            return self._in_use > 0

    def _mark_exclusive_wait(self, delta: int) -> None:
        with self._cond:
            self._exclusive_waiting = max(0, self._exclusive_waiting + delta)
            if self._exclusive_waiting == 0:
                self._cond.notify_all()

    def try_acquire(self, exclusive: bool = False) -> bool:
        with self._mu:
            if exclusive:
                if self._in_use == 0:
                    self._in_use = self._max_slots
                    return True
                return False
            if self._exclusive_waiting == 0 and self._in_use < self._max_slots:
                self._in_use += 1
                return True
            return False

    def acquire(self, blocking: bool = True, exclusive: bool = False) -> bool:
        with self._cond:
            if exclusive:
                if not blocking:
                    if self._in_use == 0:
                        self._in_use = self._max_slots
                        return True
                    return False
                self._exclusive_waiting += 1
                try:
                    while self._in_use > 0:
                        self._cond.wait()
                    self._in_use = self._max_slots
                    return True
                finally:
                    self._exclusive_waiting -= 1
                    if self._exclusive_waiting == 0:
                        self._cond.notify_all()
            if not blocking:
                if self._exclusive_waiting == 0 and self._in_use < self._max_slots:
                    self._in_use += 1
                    return True
                return False
            while self._exclusive_waiting > 0 or self._in_use >= self._max_slots:
                self._cond.wait()
            self._in_use += 1
            return True

    def release(self, exclusive: bool = False) -> None:
        with self._cond:
            slots = self._max_slots if exclusive else 1
            if self._in_use < slots:
                raise RuntimeError("release unlocked gpu_vram_lock")
            self._in_use -= slots
            self._cond.notify_all()

    def __enter__(self) -> "_GpuVramPool":
        self.acquire(blocking=True, exclusive=False)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release(exclusive=False)


cdp_lock = threading.Lock()
gpu_vram_lock = _GpuVramPool(GPU_CONCURRENCY)


@asynccontextmanager
async def acquire_cdp_lock():
    """Acquire shared Chrome CDP (:9223) lock without blocking the event loop."""
    while not cdp_lock.acquire(blocking=False):
        await asyncio.sleep(0.4)
    try:
        yield
    finally:
        cdp_lock.release()


@asynccontextmanager
async def acquire_gpu_vram_lock(*, exclusive: bool = False):
    """Acquire GPU VRAM slot(s) on the RTX 3060.

    - ``exclusive=False`` (default): 1 slot (up to ``GPU_CONCURRENCY`` shared jobs:
      Whisper, Depth, Cutout, LaMa, RIFE).
    - ``exclusive=True``: all slots (exclusive GPU access for heavy Blender renders).
    """
    if exclusive:
        gpu_vram_lock._mark_exclusive_wait(+1)
        acquired = False
        try:
            while not gpu_vram_lock.try_acquire(exclusive=True):
                await asyncio.sleep(0.25)
            acquired = True
        finally:
            gpu_vram_lock._mark_exclusive_wait(-1)
        try:
            yield
        finally:
            if acquired:
                gpu_vram_lock.release(exclusive=True)
    else:
        while not gpu_vram_lock.try_acquire(exclusive=False):
            await asyncio.sleep(0.25)
        try:
            yield
        finally:
            gpu_vram_lock.release(exclusive=False)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class DualLaneQueue:
    def __init__(
        self,
        persist_path: str = QUEUE_PATH,
        gpu_concurrency: Optional[int] = None,
    ) -> None:
        self._persist_path = persist_path
        self._lock = threading.RLock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._order: List[str] = []  # chronological job IDs
        self._lanes: Dict[str, List[str]] = {"render": [], "flow": [], "publish": [], "gpu": []}
        self._lane_concurrency: Dict[str, int] = {
            "render": 1,
            "flow": 1,
            "publish": 1,
            "gpu": GPU_CONCURRENCY if gpu_concurrency is None else max(1, int(gpu_concurrency)),
        }
        self._workers: Dict[str, List[asyncio.Task]] = {lane: [] for lane in self._lanes}
        self._runners: Dict[str, Callable[[Dict[str, Any]], Awaitable[Optional[str]]]] = {}
        self._on_cancels: Dict[str, Callable[[Dict[str, Any]], None]] = {}
        self._procs: Dict[str, Any] = {}  # job_id -> asyncio.subprocess.Process
        self._active_tasks: Dict[str, asyncio.Task] = {}  # job_id -> running coroutine task
        self._events: Dict[str, asyncio.Event] = {}
        self._listeners: List[Callable[[str, Dict[str, Any]], None]] = []
        self._last_persist_ts: float = 0.0
        self._load_recovered()

    def add_listener(self, fn: Callable[[str, Dict[str, Any]], None]) -> None:
        with self._lock:
            if fn not in self._listeners:
                self._listeners.append(fn)

    def _emit(self, event_type: str, job_pub: Dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for fn in listeners:
            try:
                fn(event_type, job_pub)
            except Exception:
                pass

    def _load_recovered(self) -> None:
        if not os.path.isfile(self._persist_path):
            return
        try:
            with open(self._persist_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            items = data.get("jobs") if isinstance(data, dict) else []
            if not isinstance(items, list):
                return
            for item in items[-MAX_RECENT:]:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                jid = str(item["id"])
                if item.get("status") in ("queued", "running"):
                    item["status"] = "error"
                    item["message"] = "Interrupted by server restart"
                    item["finished_at"] = _now_iso()
                self._jobs[jid] = item
                self._order.append(jid)
        except Exception:
            pass

    def _persist(self) -> None:
        try:
            os.makedirs(os.path.dirname(self._persist_path) or ".", exist_ok=True)
            recent_ids = self._order[-MAX_RECENT:]
            payload = {"jobs": [self._public_job(self._jobs[jid]) for jid in recent_ids if jid in self._jobs]}
            tmp = f"{self._persist_path}.tmp-{os.getpid()}-{threading.get_ident()}"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._persist_path)
        except Exception:
            pass

    def _public_job(self, job: Dict[str, Any]) -> Dict[str, Any]:
        lane = job.get("lane", "render")
        pos = 0
        if job.get("status") == "queued" and job["id"] in self._lanes.get(lane, []):
            pos = self._lanes[lane].index(job["id"]) + 1
        return {
            "id": job["id"],
            "lane": lane,
            "type": job.get("type", ""),
            "reel_id": job.get("reel_id", ""),
            "title": job.get("title", ""),
            "status": job.get("status", "queued"),
            "message": job.get("message", ""),
            "progress": job.get("progress"),
            "stage": job.get("stage", ""),
            "rendered_frames": job.get("rendered_frames"),
            "total_frames": job.get("total_frames"),
            "eta_sec": job.get("eta_sec"),
            "extra": dict(job.get("extra") or {}),
            "position": pos,
            "created_at": job.get("created_at", ""),
            "started_at": job.get("started_at", ""),
            "finished_at": job.get("finished_at", ""),
            "created_ts": job.get("created_ts", 0.0),
            "started_ts": job.get("started_ts", 0.0),
        }

    def attach_process(self, job_id: str, proc: Any) -> None:
        with self._lock:
            self._procs[job_id] = proc
            if self._jobs.get(job_id, {}).get("status") == "cancelled":
                try:
                    proc.terminate()
                except Exception:
                    pass

    def detach_process(self, job_id: str) -> None:
        with self._lock:
            self._procs.pop(job_id, None)

    def update_message(self, job_id: str, message: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job and job.get("status") in ("queued", "running"):
                job["message"] = message
                self._persist()

    def update_progress(
        self,
        job_id: str,
        progress: Optional[int],
        message: str = "",
        stage: str = "",
        rendered_frames: Optional[int] = None,
        total_frames: Optional[int] = None,
        eta_sec: Optional[int] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.get("status") not in ("queued", "running"):
                return
            prev_stage = job.get("stage", "")
            if progress is not None:
                job["progress"] = max(0, min(100, int(progress)))
            if stage:
                job["stage"] = stage
            if message:
                job["message"] = message
            if rendered_frames is not None:
                job["rendered_frames"] = rendered_frames
            if total_frames is not None:
                job["total_frames"] = total_frames
            if eta_sec is not None:
                job["eta_sec"] = eta_sec
            if isinstance(extra, dict) and extra:
                cur_extra = dict(job.get("extra") or {})
                cur_extra.update(extra)
                job["extra"] = cur_extra

            now = time.time()
            stage_changed = bool(stage and stage != prev_stage)
            if stage_changed or job.get("progress") in (0, 100) or (now - self._last_persist_ts >= 2.0):
                self._persist()
                self._last_persist_ts = now

    def enqueue(
        self,
        lane: str,
        job_type: str,
        reel_id: str,
        title: str,
        runner: Callable[[Dict[str, Any]], Awaitable[Optional[str]]],
        on_cancel: Optional[Callable[[Dict[str, Any]], None]] = None,
        deduplicate: bool = True,
    ) -> Dict[str, Any]:
        if lane not in self._lanes:
            raise ValueError(f"Unknown queue lane: {lane}")

        with self._lock:
            if deduplicate:
                for jid in reversed(self._order):
                    existing = self._jobs.get(jid)
                    if (
                        existing
                        and existing.get("type") == job_type
                        and existing.get("reel_id") == reel_id
                        and existing.get("status") in ("queued", "running")
                    ):
                        return {"deduplicated": True, "job": self._public_job(existing)}

            jid = uuid.uuid4().hex[:10]
            job = {
                "id": jid,
                "lane": lane,
                "type": job_type,
                "reel_id": reel_id,
                "title": title or reel_id,
                "status": "queued",
                "message": f"Queued in {lane} lane",
                "progress": None,
                "stage": "",
                "rendered_frames": None,
                "total_frames": None,
                "eta_sec": None,
                "extra": {},
                "created_at": _now_iso(),
                "started_at": "",
                "finished_at": "",
                "created_ts": time.time(),
                "started_ts": 0.0,
            }
            self._jobs[jid] = job
            self._order.append(jid)
            self._lanes[lane].append(jid)
            self._runners[jid] = runner
            if on_cancel:
                self._on_cancels[jid] = on_cancel
            self._events[jid] = asyncio.Event()
            if len(self._order) > MAX_RECENT * 3:
                self._prune_old()
            self._persist()
            pub = self._public_job(job)

        self._ensure_worker(lane)
        self._emit("job_queued", pub)
        return {"deduplicated": False, "job": pub}

    def _prune_old(self) -> None:
        active = {
            jid for jid, j in self._jobs.items() if j.get("status") in ("queued", "running")
        }
        keep = set(self._order[-MAX_RECENT:]) | active
        self._order = [jid for jid in self._order if jid in keep]
        for jid in list(self._jobs.keys()):
            if jid not in keep:
                self._jobs.pop(jid, None)
                self._runners.pop(jid, None)
                self._on_cancels.pop(jid, None)
                self._events.pop(jid, None)

    def _ensure_worker(self, lane: str) -> None:
        alive = [w for w in self._workers.get(lane, []) if w is not None and not w.done()]
        max_w = self._lane_concurrency.get(lane, 1)
        with self._lock:
            pending = len(self._lanes.get(lane, []))
        needed = min(max_w - len(alive), pending)
        for _ in range(max(0, needed)):
            alive.append(asyncio.create_task(self._lane_loop(lane)))
        self._workers[lane] = alive

    async def _lane_loop(self, lane: str) -> None:
        while True:
            jid: Optional[str] = None
            runner: Optional[Callable[[Dict[str, Any]], Awaitable[Optional[str]]]] = None
            job_snapshot: Optional[Dict[str, Any]] = None
            with self._lock:
                while self._lanes[lane]:
                    cand = self._lanes[lane].pop(0)
                    job = self._jobs.get(cand)
                    if job and job.get("status") == "queued":
                        jid = cand
                        job["status"] = "running"
                        job["started_at"] = _now_iso()
                        job["started_ts"] = time.time()
                        job["message"] = "Running…"
                        if job.get("progress") is None and lane in ("render", "publish", "gpu"):
                            job["progress"] = 0
                        if not job.get("stage"):
                            job["stage"] = "preparing" if lane in ("render", "gpu") else "running"
                        runner = self._runners.get(jid)
                        job_snapshot = dict(job)
                        self._persist()
                        break
            if not jid or not runner or not job_snapshot:
                return

            task = asyncio.create_task(runner(job_snapshot))
            with self._lock:
                self._active_tasks[jid] = task
            terminal_event: Optional[str] = None
            terminal_pub: Optional[Dict[str, Any]] = None
            try:
                msg = await task
                with self._lock:
                    cur = self._jobs.get(jid)
                    if cur and cur.get("status") != "cancelled":
                        cur["status"] = "done"
                        cur["progress"] = 100
                        cur["stage"] = "done"
                        cur["message"] = msg or "Done"
                        cur["finished_at"] = _now_iso()
                        terminal_event = "job_finished"
                        terminal_pub = self._public_job(cur)
            except asyncio.CancelledError:
                with self._lock:
                    cur = self._jobs.get(jid)
                    if cur:
                        cur["status"] = "cancelled"
                        cur["message"] = cur.get("message") or "Cancelled by user"
                        cur["finished_at"] = _now_iso()
            except Exception as exc:
                with self._lock:
                    cur = self._jobs.get(jid)
                    if cur and cur.get("status") != "cancelled":
                        cur["status"] = "error"
                        cur["message"] = str(exc) or "Failed"
                        cur["finished_at"] = _now_iso()
                        terminal_event = "job_failed"
                        terminal_pub = self._public_job(cur)
            finally:
                with self._lock:
                    self._active_tasks.pop(jid, None)
                    self._procs.pop(jid, None)
                    self._runners.pop(jid, None)
                    self._on_cancels.pop(jid, None)
                    ev = self._events.get(jid)
                    if ev:
                        ev.set()
                    self._persist()
                if terminal_event and terminal_pub:
                    self._emit(terminal_event, terminal_pub)

    async def wait_for(self, job_id: str, timeout: float = 180.0) -> Optional[Dict[str, Any]]:
        ev = self._events.get(job_id)
        if ev:
            await asyncio.wait_for(ev.wait(), timeout=timeout)
        return self.get_job(job_id)

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            return self._public_job(job) if job else None

    def cancel(self, job_id: str) -> Optional[Dict[str, Any]]:
        on_cancel = None
        proc = None
        task = None
        job_copy = None
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            st = job.get("status")
            if st in ("done", "error", "cancelled"):
                return self._public_job(job)
            job["status"] = "cancelled"
            job["message"] = "Cancelled by user"
            job["finished_at"] = _now_iso()
            lane = job.get("lane", "render")
            if job_id in self._lanes.get(lane, []):
                self._lanes[lane].remove(job_id)
            on_cancel = self._on_cancels.pop(job_id, None)
            proc = self._procs.get(job_id)
            task = self._active_tasks.get(job_id)
            ev = self._events.get(job_id)
            if ev and st == "queued":
                ev.set()
            job_copy = dict(job)
            self._persist()

        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if task is not None and not task.done():
            task.cancel()
        if on_cancel and job_copy:
            try:
                on_cancel(job_copy)
            except Exception:
                pass
        return self._public_job(job_copy) if job_copy else None

    def active_jobs_for_reel(self, reel_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                self._public_job(j)
                for j in self._jobs.values()
                if j.get("reel_id") == reel_id and j.get("status") in ("queued", "running")
            ]

    def cancel_for_reel(self, reel_id: str) -> List[Dict[str, Any]]:
        active = self.active_jobs_for_reel(reel_id)
        cancelled: List[Dict[str, Any]] = []
        for j in active:
            prev_status = j.get("status")
            res = self.cancel(j["id"])
            if res:
                cancelled.append({
                    "id": j["id"],
                    "type": j.get("type"),
                    "lane": j.get("lane"),
                    "previous_status": prev_status,
                })
        return cancelled
        return self.get_job(job_id)

    def clear_history(self) -> int:
        with self._lock:
            removed = 0
            keep_ids = []
            for jid in self._order:
                job = self._jobs.get(jid)
                if job and job.get("status") in ("queued", "running"):
                    keep_ids.append(jid)
                else:
                    self._jobs.pop(jid, None)
                    self._runners.pop(jid, None)
                    self._on_cancels.pop(jid, None)
                    self._events.pop(jid, None)
                    removed += 1
            self._order = keep_ids
            self._persist()
            return removed

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            running = []
            queued = []
            recent = []
            for jid in self._order:
                job = self._jobs.get(jid)
                if not job:
                    continue
                pub = self._public_job(job)
                st = pub["status"]
                if st == "running":
                    running.append(pub)
                elif st == "queued":
                    queued.append(pub)
                else:
                    recent.append(pub)
            recent.reverse()
            return {
                "active_count": len(running) + len(queued),
                "running": running,
                "queued": queued,
                "recent": recent[:15],
            }


queue = DualLaneQueue()
