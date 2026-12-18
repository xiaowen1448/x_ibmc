from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from typing import Any


_LOCK = threading.RLock()
_JOBS: dict[str, dict[str, Any]] = {}


def start_job(kind: str, worker: Callable[[], Any]) -> dict[str, Any]:
    with _LOCK:
        running = next((job for job in _JOBS.values() if job["kind"] == kind and job["status"] == "running"), None)
        if running:
            return running
        job_id = uuid.uuid4().hex
        job = {"id": job_id, "kind": kind, "status": "running", "started_at": time.time(), "finished_at": 0, "message": "正在更新官方数据"}
        _JOBS[job_id] = job

    def run() -> None:
        try:
            result = worker()
            with _LOCK:
                job.update({"status": "success", "finished_at": time.time(), "message": "官方数据已更新并保存", "result": result})
        except Exception as exc:
            with _LOCK:
                job.update({"status": "error", "finished_at": time.time(), "message": str(exc)})

    threading.Thread(target=run, daemon=True).start()
    return job


def get_job(job_id: str) -> dict[str, Any] | None:
    with _LOCK:
        job = _JOBS.get(job_id)
        return dict(job) if job else None


def latest_job(kind: str) -> dict[str, Any] | None:
    with _LOCK:
        jobs = [job for job in _JOBS.values() if job["kind"] == kind]
        return dict(max(jobs, key=lambda job: job["started_at"])) if jobs else None
