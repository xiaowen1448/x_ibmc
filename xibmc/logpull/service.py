"""日志拉取任务的后台执行器。

采集可能跑几十秒到几分钟（``journalctl``、``Get-WinEvent``、几百 MB 日志下载），
不能占着 HTTP 请求。这里用有界队列 + 常驻 daemon 线程：接口只负责建任务入队，
状态轮询走 :func:`status`。
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import Any, Optional

from .. import storage
from . import runner

log = logging.getLogger("xibmc.logpull.service")

_QUEUE: "queue.Queue[str]" = queue.Queue()
_THREADS: list[threading.Thread] = []
_STARTED = threading.Event()
_CANCELS: dict[str, threading.Event] = {}
_LOCK = threading.Lock()


def _worker(index: int) -> None:
    while True:
        job_id = _QUEUE.get()
        cancel = _CANCELS.get(job_id)
        try:
            if cancel is not None and cancel.is_set():
                storage.update_log_pull_job(job_id, status="failed",
                                            message="任务已取消", finished_at=_now())
                continue
            log.info("开始日志拉取任务 %s", job_id)
            runner.run_job(job_id, cancel=cancel)
            log.info("日志拉取任务 %s 完成", job_id)
        except Exception as exc:  # noqa: BLE001 - run_job 已落库，这里只记日志
            log.warning("日志拉取任务 %s 异常：%s", job_id, exc)
        finally:
            with _LOCK:
                _CANCELS.pop(job_id, None)
            _QUEUE.task_done()


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def start(workers: Optional[int] = None) -> None:
    """启动执行器（幂等）。进程重启时把中断的任务复位，避免永远转圈。"""
    if _STARTED.is_set():
        return
    from .. import config
    n = max(1, int(workers or config.LOG_PULL_WORKERS))
    storage.reset_log_pull_jobs()
    for i in range(n):
        t = threading.Thread(target=_worker, args=(i,), daemon=True,
                             name=f"logpull-{i}")
        t.start()
        _THREADS.append(t)
    _STARTED.set()
    log.info("日志拉取执行器已启动（%d 个 worker）", n)


def enqueue(job_id: str) -> None:
    """把任务放进队列；执行器未启动时先拉起。"""
    start()
    with _LOCK:
        _CANCELS[str(job_id)] = threading.Event()
    _QUEUE.put(str(job_id))


def cancel(job_id: str) -> bool:
    """请求取消：已在跑的置位，还在排队的直接标记失败。"""
    with _LOCK:
        event = _CANCELS.get(str(job_id))
    if event is not None:
        event.set()
        return True
    job = storage.get_log_pull_job(job_id)
    if job and job.get("status") == "pending":
        storage.update_log_pull_job(job_id, status="failed", message="任务已取消",
                                    finished_at=_now())
        return True
    return False


def status() -> dict[str, Any]:
    return {
        "started": _STARTED.is_set(),
        "workers": len(_THREADS),
        "queued": _QUEUE.qsize(),
        "running": sum(1 for j in storage.list_log_pull_jobs(200, "running")),
    }


def reset_for_tests() -> None:
    """测试用：清空队列与取消标记（不杀线程，线程是 daemon，随进程退出）。"""
    while not _QUEUE.empty():
        try:
            _QUEUE.get_nowait()
            _QUEUE.task_done()
        except queue.Empty:
            break
    with _LOCK:
        _CANCELS.clear()
