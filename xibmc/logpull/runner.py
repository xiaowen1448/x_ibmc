"""采集执行：把日志源定义变成磁盘上的文件与一个 zip 包。

关键取舍：
- 单个源失败（目录不存在、权限不足、命令报错）只记 warning 不中断整任务——
  现场机器五花八门，一个 /var/log/audit 不该让整次采集失败；
- 体积/文件数双上限，超限即停并在 message 里说明，避免把平台磁盘撑满；
- 全程可取消（服务重启 / 用户点停止），取消时不留半成品 zip。
"""

from __future__ import annotations

import logging
import re
import shutil
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .. import config, storage
from . import sources as src
from .transports import CommandResult, RemoteFile, Transport, TransportError

log = logging.getLogger("xibmc.logpull.runner")

Progress = Optional[Callable[[dict[str, Any]], None]]


@dataclass
class Limits:
    max_bytes: int = config.LOG_PULL_MAX_BYTES
    max_files: int = config.LOG_PULL_MAX_FILES


@dataclass
class CollectReport:
    files: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    total_bytes: int = 0
    truncated: bool = False

    def as_message(self) -> str:
        parts = [f"采集 {len(self.files)} 个文件 / {_fmt(self.total_bytes)}"]
        if self.truncated:
            parts.append("已达体积或文件数上限，结果已截断")
        if self.warnings:
            parts.append(f"{len(self.warnings)} 个源被跳过")
        return "；".join(parts)


def _fmt(size: int) -> str:
    step = 1024.0
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < step:
            return f"{value:.0f}{unit}" if unit == "B" else f"{value:.1f}{unit}"
        value /= step
    return f"{value:.1f}PB"


_INVALID = re.compile(r'[<>:"|?*\x00-\x1f]')


def safe_rel(remote_path: str) -> str:
    """把远端路径压成安全的相对路径（去掉盘符/反斜杠/非法字符）。"""
    text = str(remote_path or "").replace("\\", "/").strip()
    text = re.sub(r"^/?([A-Za-z]):/", lambda m: m.group(1).upper() + "/", text)
    parts: list[str] = []
    for seg in text.split("/"):
        if seg in ("", ".", ".."):
            continue
        seg = _INVALID.sub("_", seg).strip()
        if seg:
            parts.append(seg[:120])
    return "/".join(parts) or "file"


class Collector:
    """一次采集的上下文：目录、配额、取消标记。"""

    def __init__(self, job: dict[str, Any], transport: Transport,
                 progress: Progress = None, cancel: Optional[threading.Event] = None) -> None:
        self.job = job
        self.transport = transport
        self.progress = progress
        self.cancel = cancel or threading.Event()
        limits = job.get("limits") or {}
        self.limits = Limits(
            max_bytes=int(limits.get("max_bytes") or config.LOG_PULL_MAX_BYTES),
            max_files=int(limits.get("max_files") or config.LOG_PULL_MAX_FILES),
        )
        self.root = job_root(job)
        self.workdir = self.root / "files"
        self.report = CollectReport()
        self._used: set[str] = set()
        # 已抓过的远端路径：多个源目录重叠时（/var/log 与 /var/log/audit）不重复下载，
        # 审计日志动辄几百 MB，重复一遍纯属浪费
        self._seen_remote: set[str] = set()

    # ---- 主流程 ----

    def run(self, source_list: list[Any]) -> CollectReport:
        self.workdir.mkdir(parents=True, exist_ok=True)
        os_family = self.transport.os_family or self.job.get("os_family") or ""
        usable = src.filter_by_os(source_list, os_family)
        skipped = [s for s in source_list if s not in usable]
        for s in skipped:
            self.report.warnings.append(f"{s.key} 不属于 {os_family or '未知系统'}，已跳过")
        if not usable:
            raise TransportError(
                f"没有适用于 {os_family or '目标系统'} 的日志源，请在任务里重新勾选")

        for source in usable:
            if self.cancel.is_set():
                raise TransportError("任务已取消")
            if self._exhausted():
                self.report.truncated = True
                break
            try:
                if isinstance(source, src.PathSource):
                    self._collect_path(source)
                else:
                    self._collect_command(source)
            except TransportError:
                # 通道级错误（连接断、执行超时）：整任务失败，重试才有意义
                raise
            except Exception as exc:  # noqa: BLE001 - 单个源异常不拖垮整任务
                log.warning("采集源 %s 失败：%s", source.key, exc)
                self.report.warnings.append(f"{source.key}：{exc.__class__.__name__}: {exc}")
            self._emit()
        return self.report

    # ---- 两类源 ----

    def _collect_path(self, source: src.PathSource) -> None:
        matches = self.transport.list_matching(
            source.path, source.patterns, source.recursive, source.max_files)
        if not matches:
            if not source.optional:
                self.report.warnings.append(f"{source.key}：{source.path} 下没有匹配文件")
            return
        for remote in matches:
            if self.cancel.is_set():
                raise TransportError("任务已取消")
            if self._exhausted():
                self.report.truncated = True
                self.report.warnings.append(
                    f"{source.key}：已达总上限，剩余文件未采集")
                return
            if remote.size > source.max_bytes:
                self.report.warnings.append(
                    f"{source.key}：{remote.name} 超过单文件上限"
                    f"（{_fmt(remote.size)} > {_fmt(source.max_bytes)}），已跳过")
                continue
            seen = remote.path.replace("\\", "/").lower()
            if seen in self._seen_remote:
                continue
            self._seen_remote.add(seen)
            rel = f"{source.key}/{safe_rel(remote.path)}"
            local = self._unique(rel)
            try:
                self.transport.fetch(remote, local)
            except TransportError:
                local.unlink(missing_ok=True)
                raise
            except Exception as exc:  # noqa: BLE001
                local.unlink(missing_ok=True)
                self.report.warnings.append(
                    f"{source.key}：{remote.path} 下载失败（{exc.__class__.__name__}）")
                continue
            self._record(source, local, remote)

    def _collect_command(self, source: src.CommandSource) -> None:
        runner = (self.transport.run_privileged
                  if getattr(source, "sudo", False)
                  and hasattr(self.transport, "run_privileged")
                  else self.transport.run)
        result: CommandResult = runner(source.command, timeout=config.LOG_PULL_TIMEOUT)
        if not result.ok:
            # wevtutil / journalctl 对不存在的日志名返回非 0，属可选失败
            if not source.optional:
                self.report.warnings.append(
                    f"{source.key}：命令退出码 {result.exit_code}"
                    + (f"（{result.stderr.strip()[:120]}）" if result.stderr.strip() else ""))
            return
        rel = self._unique(f"{source.key}/{safe_rel(source.filename)}")
        text = result.stdout or ""
        if not text.strip() and result.stderr.strip():
            # 有些命令把有用信息写 stderr（例如 journalctl 权限提示）
            text = result.stderr
        # newline=""：不要按平台把 \n 改写成 \r\n，日志原文落地才有意义
        with open(rel, "w", encoding="utf-8", errors="replace", newline="") as fh:
            fh.write(text)
        self._record(source, rel, None, stderr=result.stderr)

    # ---- 辅助 ----

    def _exhausted(self) -> bool:
        return (self.report.total_bytes >= self.limits.max_bytes
                or len(self.report.files) >= self.limits.max_files)

    def _unique(self, rel: str) -> Path:
        candidate = rel
        n = 2
        while candidate.lower() in self._used:
            stem, dot, ext = candidate.rpartition(".")
            candidate = f"{stem}__{n}{dot}{ext}" if dot else f"{candidate}__{n}"
            n += 1
        self._used.add(candidate.lower())
        path = self.workdir / candidate
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def _record(self, source: Any, local: Path, remote: Optional[RemoteFile],
                stderr: str = "") -> None:
        try:
            size = local.stat().st_size
        except OSError:
            size = 0
        if size == 0 and remote is None:
            self.report.warnings.append(f"{source.key}：命令无输出")
            local.unlink(missing_ok=True)
            self._used.discard(str(local.relative_to(self.workdir)).lower())
            return
        self.report.total_bytes += size
        self.report.files.append({
            "path": str(local.relative_to(self.workdir)).replace("\\", "/"),
            "size": size,
            "source": source.key,
            "remote": remote.path if remote else source.command,
            "mtime": remote.mtime if remote else 0.0,
            "stderr": (stderr or "")[:400],
        })
        self._emit()

    def _emit(self) -> None:
        if self.progress:
            try:
                self.progress({"files": len(self.report.files),
                               "total_bytes": self.report.total_bytes,
                               "warnings": len(self.report.warnings)})
            except Exception:  # noqa: BLE001 - 进度回调失败不影响采集
                pass


def make_archive(workdir: Path, archive: Path) -> int:
    """把采集目录打成 zip（保留相对路径），返回包体积。"""
    archive.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(workdir.rglob("*")):
            if path.is_file():
                zf.write(path, arcname=str(path.relative_to(workdir)).replace("\\", "/"))
    return archive.stat().st_size


def cleanup(job_id: str) -> None:
    """删除任务落地的目录与 zip。"""
    job = storage.get_log_pull_job(job_id) or {}
    shutil.rmtree(job_root(job), ignore_errors=True)


def job_root(job: dict[str, Any]) -> Path:
    """关联采集记录时，日志落到该主机的采集目录。"""
    record_id = str(job.get("record_id") or "")
    if record_id:
        from .. import os_config

        record = os_config.get_record(record_id)
        if record:
            return os_config.collection_json_path(record).parent / "logs" / str(job["id"])
    return config.LOG_PULL_DIR / str(job["id"])


def run_job(job_id: str, progress: Progress = None,
            cancel: Optional[threading.Event] = None) -> dict[str, Any]:
    """执行一个日志拉取任务并回写状态。返回任务记录（含明文密码，调用方自行处置）。"""
    from .probe import pick_transport, probe_transports
    from .transports import open_transport

    job = storage.get_log_pull_job(job_id, with_secret=True)
    if not job:
        raise TransportError(f"任务不存在：{job_id}")
    cancel = cancel or threading.Event()

    storage.update_log_pull_job(job_id, status="running", message="正在连接目标…",
                                finished_at="")
    transport: Optional[Transport] = None
    try:
        host = job["host"]
        port = int(job.get("port") or 0)
        preferred = str(job.get("transport") or "auto")
        probe = probe_transports(host, port=port, timeout=5.0,
                                 os_family=job.get("os_family") or "")
        kind, prt = pick_transport(probe, preferred)
        if not kind:
            detail = "；".join(f"{c['port']}/{c['transport']}:{c['detail']}"
                              for c in probe["candidates"])
            raise TransportError(
                f"没有可达通道（{detail}）。Linux 确认 22 端口；Windows 需开启 "
                "OpenSSH Server（22）或 WinRM（5985/5986）")

        transport = open_transport(host, prt, kind, job.get("username") or "",
                                   job.get("password") or "",
                                   timeout=config.LOG_PULL_TIMEOUT)
        transport.connect()
        storage.update_log_pull_job(job_id, transport_used=kind, port=prt,
                                    os_family=transport.os_family or job.get("os_family"),
                                    message=f"已连接（{kind}:{prt}），开始采集…")

        source_list = src.resolve_sources(job.get("sources") or [],
                                          transport.os_family or "")
        collector = Collector(job, transport, progress=progress, cancel=cancel)
        report = collector.run(source_list)

        archive = collector.root / f"logs-{host}-{kind}.zip"
        make_archive(collector.workdir, archive)
        storage.update_log_pull_job(
            job_id, status="ok", files=report.files, total_bytes=report.total_bytes,
            file_count=len(report.files), archive=str(archive),
            message=report.as_message(), finished_at=_now())
        if job.get("record_id"):
            from .. import os_config

            os_config.attach_log_job(str(job["record_id"]), job_id, report.files)
        return storage.get_log_pull_job(job_id) or {}
    except Exception as exc:  # noqa: BLE001 - 任何失败都要落库，前端才看得见
        log.warning("日志拉取任务 %s 失败：%s", job_id, exc)
        storage.update_log_pull_job(job_id, status="failed",
                                    message=f"{exc.__class__.__name__}: {exc}",
                                    finished_at=_now())
        raise
    finally:
        if transport is not None:
            transport.close()


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
