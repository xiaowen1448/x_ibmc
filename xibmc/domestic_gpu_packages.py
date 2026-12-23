from __future__ import annotations

import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen

from . import config


_LOCK = threading.RLock()
_JOBS: dict[str, dict[str, Any]] = {}
_PAUSE_EVENTS: dict[str, threading.Event] = {}
PACKAGE_ROOT = config.DATA_DIR / "gpu_packages"
PACKAGE_ROOT.mkdir(parents=True, exist_ok=True)


def list_jobs() -> list[dict[str, Any]]:
    with _LOCK:
        return sorted((dict(job) for job in _JOBS.values()), key=lambda job: job["started_at"], reverse=True)


def _paths(profile: dict[str, Any], url: str) -> tuple[Path, Path]:
    folder_name = re.sub(r"[\\/:*?\"<>|]", "_", str(profile.get("name") or "未分类")).strip() or "未分类"
    filename = unquote(Path(urlparse(url).path).name)
    if not filename or filename != Path(filename).name:
        raise ValueError("安装包文件名不合法")
    destination = PACKAGE_ROOT / folder_name / filename
    destination.parent.mkdir(parents=True, exist_ok=True)
    return destination, destination.with_suffix(destination.suffix + ".part")


def _run_job(job: dict[str, Any], url: str, destination: Path, temporary: Path, pause_event: threading.Event) -> None:
    try:
        offset = temporary.stat().st_size if temporary.exists() else 0
        headers = {"User-Agent": "Mozilla/5.0"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        request = Request(url, headers=headers)
        with urlopen(request, timeout=60) as response:
            if offset and response.status != 206:
                offset = 0
            content_range = response.headers.get("Content-Range")
            total = int(content_range.split("/")[-1]) if content_range else int(response.headers.get("Content-Length") or 0)
            mode = "ab" if offset else "wb"
            downloaded = offset
            with _LOCK:
                job.update({"total_bytes": total, "downloaded_bytes": downloaded, "path": str(destination)})
                job["progress"] = int(downloaded * 100 / total) if total else 0
            with temporary.open(mode) as target:
                while chunk := response.read(1024 * 1024):
                    if pause_event.is_set():
                        with _LOCK:
                            job.update({"status": "paused", "downloaded_bytes": downloaded, "progress": int(downloaded * 100 / total) if total else 0})
                        return
                    target.write(chunk)
                    downloaded += len(chunk)
                    with _LOCK:
                        job["downloaded_bytes"] = downloaded
                        job["progress"] = int(downloaded * 100 / total) if total else 0
        temporary.replace(destination)
        with _LOCK:
            job.update({"status": "success", "finished_at": time.time(), "path": str(destination), "progress": 100})
    except Exception as exc:
        with _LOCK:
            job.update({"status": "error", "finished_at": time.time(), "error": str(exc)})


def start_download(profile: dict[str, Any], component: str, url: str = "") -> dict[str, Any]:
    urls = {"driver": profile.get("driver_url"), "firmware": profile.get("firmware_url"), "cann": profile.get("cann_url")}
    url = str(url or urls.get(component) or "")
    if not url or not url.endswith(".run"):
        raise ValueError("该组件没有可下载的 Runfile 地址")
    destination, temporary = _paths(profile, url)
    with _LOCK:
        existing = next((job for job in _JOBS.values() if job["profile_id"] == profile.get("id") and job["component"] == component and job["status"] in ("running", "pausing", "paused")), None)
        if existing:
            if existing["status"] == "paused":
                return resume_download(existing["id"])
            return dict(existing)
        job_id = uuid.uuid4().hex
        job = {"id": job_id, "profile_id": profile.get("id", ""), "component": component, "status": "running", "started_at": time.time(), "finished_at": 0, "path": str(destination), "url": url, "error": "", "total_bytes": 0, "downloaded_bytes": 0, "progress": 0}
        _JOBS[job_id] = job
        pause_event = threading.Event()
        _PAUSE_EVENTS[job_id] = pause_event
    threading.Thread(target=_run_job, args=(job, url, destination, temporary, pause_event), daemon=True).start()
    return dict(job)


def pause_download(job_id: str) -> dict[str, Any]:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job or job["status"] != "running":
            raise ValueError("下载任务不存在或已结束")
        job["status"] = "pausing"
        _PAUSE_EVENTS[job_id].set()
        return dict(job)


def resume_download(job_id: str) -> dict[str, Any]:
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job:
            raise ValueError("下载任务不存在")
        if job["status"] == "running":
            return dict(job)
        if job["status"] != "paused":
            raise ValueError("当前任务状态不支持继续下载")
        job["status"] = "running"
        job["error"] = ""
        pause_event = threading.Event()
        _PAUSE_EVENTS[job_id] = pause_event
        destination = Path(job["path"])
        temporary = destination.with_suffix(destination.suffix + ".part")
        url = job["url"]
    threading.Thread(target=_run_job, args=(job, url, destination, temporary, pause_event), daemon=True).start()
    return dict(job)
