"""远端日志拉取接口（``/api/log-pull``）。

三条链路共用一套任务记录：
- 拉取：Linux SSH / Windows OpenSSH 或 WinRM（见 :mod:`xibmc.logpull`）；
- 推送：目标机跑收集脚本把包 POST 到 ``/upload``，用于只允许出站的隔离网络；
- 产物：每个任务一个 zip，可整包下载，也可按文件在线预览文本。

任务异步执行：接口只建任务入队，状态由前端轮询 ``GET /jobs/{id}``。
"""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse

from ... import config, logpull, storage

router = APIRouter(prefix="/log-pull", tags=["log-pull"])
log = logging.getLogger("xibmc.api.routes.log_pull")

# 单文件在线预览的读取上限：日志可能几百 MB，浏览器里只看头部就够
PREVIEW_MAX_BYTES = 512 * 1024
# 推送上传的体积上限（推送的包通常几十 MB，给到 1 GB 兜底）
UPLOAD_MAX_BYTES = 1024 * 1024 ** 2


# ============================ 源与脚本 ============================

@router.get("/sources")
async def list_sources(os_family: str = "") -> dict[str, Any]:
    """预置日志源清单（含默认勾选与分组）。"""
    return {
        "ok": True,
        "os_family": os_family,
        "items": logpull.source_catalog(os_family),
        "defaults": {k: list(v) for k, v in logpull.DEFAULT_SOURCES.items()},
    }


@router.get("/push-script/{os_family}")
async def download_push_script(os_family: str, server: str = "",
                               token: str = "") -> Any:
    """下载推送收集脚本（windows / linux）。"""
    kind = (os_family or "").lower()
    if kind not in ("windows", "linux"):
        raise HTTPException(status_code=400, detail="os_family 只能是 windows 或 linux")
    content = logpull.render_push_script(kind, server=server, token=token)
    return PlainTextResponse(
        content, media_type=logpull.script_media_type(kind),
        headers={"Content-Disposition":
                 f'attachment; filename="{logpull.script_name(kind)}"',
                 "Cache-Control": "no-store, max-age=0"})


@router.get("/push-info")
async def push_info() -> dict[str, Any]:
    """推送模式说明：上传地址、部署命令。"""
    return {"ok": True, **logpull.push_describe()}


# ============================ 探测 ============================

@router.post("/probe")
async def probe(payload: dict[str, Any]) -> dict[str, Any]:
    """探测目标可达的传输通道（只探端口，不带凭据）。"""
    host = str((payload or {}).get("host") or "").strip()
    if not host:
        raise HTTPException(status_code=400, detail="缺少 host")
    port = int((payload or {}).get("port") or 0)
    result = logpull.probe_transports(host, port=port, timeout=3.0,
                                      os_family=str((payload or {}).get("os_family") or ""))
    kind, prt = logpull.pick_transport(result, str((payload or {}).get("transport") or "auto"))
    return {"ok": True, **result, "chosen": {"transport": kind, "port": prt}}


# ============================ 任务 ============================

@router.post("/jobs")
async def create_job(payload: dict[str, Any]) -> dict[str, Any]:
    """创建并开始一次日志拉取。

    入参：``{name, host, serial, port, os_family, username, password,
    transport, sources[], limits{}}``；``serial`` 可从装机档案里取 IP 与主机名。
    """
    body = payload or {}
    host = str(body.get("host") or "").strip()
    name = str(body.get("name") or "").strip()
    serial = str(body.get("serial") or "").strip()
    if not host and serial:
        machine = storage.get_pxe_machine(serial)
        if machine:
            host = str(machine.get("mg_ip") or "").strip()
            name = name or str(machine.get("hostname") or serial)
    if not host:
        raise HTTPException(status_code=400, detail="缺少 host（或可用 serial 从档案解析）")

    os_family = str(body.get("os_family") or "auto").lower()
    if os_family not in ("linux", "windows", "auto"):
        raise HTTPException(status_code=400, detail="os_family 只能是 linux/windows/auto")
    transport = str(body.get("transport") or "auto").lower()
    if transport not in ("auto", "ssh", "winrm"):
        raise HTTPException(status_code=400, detail="transport 只能是 auto/ssh/winrm")

    keys = [str(k) for k in (body.get("sources") or []) if str(k).strip()]
    if not keys:
        keys = list(logpull.default_keys(os_family)) if os_family != "auto" else \
            list(logpull.DEFAULT_SOURCES["linux"]) + list(logpull.DEFAULT_SOURCES["windows"])
    limits = body.get("limits") or {}
    limits = {
        "max_bytes": int(limits.get("max_bytes") or config.LOG_PULL_MAX_BYTES),
        "max_files": int(limits.get("max_files") or config.LOG_PULL_MAX_FILES),
    }
    try:
        job = storage.add_log_pull_job({
            "name": name or host,
            "host": host,
            "port": int(body.get("port") or 0),
            "os_family": os_family,
            "username": str(body.get("username") or ""),
            "password": str(body.get("password") or ""),
            "transport": transport,
            "record_id": str(body.get("record_id") or ""),
            "sources": keys,
            "limits": limits,
            "status": "pending",
            "message": "排队中",
        })
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logpull.enqueue(job["id"])
    return {"ok": True, "job": job}


@router.get("/jobs")
async def list_jobs(limit: int = 100, status: str = "") -> dict[str, Any]:
    items = storage.list_log_pull_jobs(limit, status)
    return {"ok": True, "count": len(items), "items": items,
            "executor": logpull.status()}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str) -> dict[str, Any]:
    job = storage.get_log_pull_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    workdir = logpull.job_root(job) / "files"
    archive = Path(str(job.get("archive") or ""))
    previewable = 0
    for item in job.get("files", []):
        local = workdir / str(item.get("path") or "")
        size = local.stat().st_size if local.is_file() else \
            logpull.entry_size(archive, str(item.get("path") or ""))
        if size is not None and size <= PREVIEW_MAX_BYTES:
            previewable += 1
    job["previewable"] = previewable
    return {"ok": True, "job": job}


@router.post("/jobs/{job_id}/retry")
async def retry_job(job_id: str) -> dict[str, Any]:
    job = storage.get_log_pull_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    if job.get("status") in ("pending", "running"):
        raise HTTPException(status_code=400, detail="任务仍在进行中")
    storage.update_log_pull_job(job_id, status="pending", message="排队中",
                                finished_at="", transport_used="")
    logpull.enqueue(job_id)
    return {"ok": True, "job": storage.get_log_pull_job(job_id)}


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str) -> dict[str, Any]:
    job = storage.get_log_pull_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    stopped = logpull.cancel(job_id)
    if not stopped:
        raise HTTPException(status_code=400, detail="任务已结束，无需取消")
    return {"ok": True, "job": storage.get_log_pull_job(job_id)}


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str) -> dict[str, Any]:
    job = storage.get_log_pull_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    logpull.cancel(job_id)
    logpull.cleanup(job_id)
    storage.delete_log_pull_job(job_id)
    return {"ok": True, "deleted": job_id}


@router.get("/jobs/{job_id}/download")
async def download_job(job_id: str) -> Any:
    job = storage.get_log_pull_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    archive = Path(str(job.get("archive") or ""))
    if not archive.is_file():
        raise HTTPException(status_code=404,
                            detail="归档不存在或已被清理，请重新采集")
    return FileResponse(archive, filename=archive.name,
                        media_type="application/octet-stream")


@router.get("/jobs/{job_id}/file")
async def preview_file(job_id: str, path: str = Query(...)) -> Any:
    """在线预览任务里的单个文本文件（路径必须落在该任务目录内）。

    拉取任务读解出来的文件；推送任务没有解压，直接从归档里按条目名读。
    """
    job = storage.get_log_pull_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    raw = str(path or "")
    rel = raw.replace("\\", "/")
    # 只接受任务目录内的相对路径：绝对路径、盘符、.. 一律拒绝
    if (not rel.strip() or ".." in rel.split("/") or rel.startswith("/")
            or re.match(r"^[A-Za-z]:", rel)):
        raise HTTPException(status_code=400, detail="路径必须是任务目录内的相对路径")
    rel = rel.lstrip("/")
    workdir = (logpull.job_root(job) / "files").resolve()
    target = (workdir / rel).resolve()
    try:
        target.relative_to(workdir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="非法路径") from exc

    raw = b""
    size = 0
    if target.is_file():
        size = target.stat().st_size
        with open(target, "rb") as fh:
            raw = fh.read(PREVIEW_MAX_BYTES)
    else:
        archive = Path(str(job.get("archive") or ""))
        size = logpull.entry_size(archive, rel) or 0
        payload = logpull.read_entry(archive, rel, max_bytes=PREVIEW_MAX_BYTES)
        if payload is None:
            raise HTTPException(status_code=404, detail="文件不存在")
        raw = payload

    text = raw.decode("utf-8", errors="replace")
    truncated = size > len(raw)
    return PlainTextResponse(
        text + (f"\n…… 仅显示前 {PREVIEW_MAX_BYTES} 字节，完整内容请下载归档"
                if truncated else ""),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-store, max-age=0",
                 "X-Xibmc-Truncated": "1" if truncated else "0"})


# ============================ 推送上传 ============================

@router.post("/upload")
async def upload(request: Request, file: Optional[UploadFile] = File(None)) -> dict[str, Any]:
    """接收推送上来的日志包（multipart ``file`` 字段或裸 body）。

    元数据走查询参数或表单字段：``host`` / ``kind`` / ``token``。
    """
    params = dict(request.query_params)
    form = await request.form()
    for key in ("host", "kind", "token"):
        if key not in params and key in form:
            params[key] = str(form.get(key) or "")
    host = str(params.get("host") or "").strip() or "unknown"
    kind = str(params.get("kind") or "").strip() or "push"

    import uuid
    job_id = uuid.uuid4().hex[:12]
    dest_dir = config.LOG_PULL_DIR / "pushed" / job_id
    dest_dir.mkdir(parents=True, exist_ok=True)

    filename = ""
    if file is not None and file.filename:
        filename = Path(file.filename).name
    elif "file" in form and hasattr(form["file"], "filename"):
        filename = Path(str(form["file"].filename)).name
    if not filename:
        filename = f"logs-{host}"
    dest = dest_dir / filename

    written = 0
    try:
        if file is not None:
            with open(dest, "wb") as fh:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > UPLOAD_MAX_BYTES:
                        raise HTTPException(status_code=413,
                                            detail=f"上传超过 {UPLOAD_MAX_BYTES // 1024 ** 2} MB 上限")
                    fh.write(chunk)
        else:
            with open(dest, "wb") as fh:
                async for chunk in request.stream():
                    written += len(chunk)
                    if written > UPLOAD_MAX_BYTES:
                        raise HTTPException(status_code=413,
                                            detail=f"上传超过 {UPLOAD_MAX_BYTES // 1024 ** 2} MB 上限")
                    fh.write(chunk)
    except HTTPException:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise HTTPException(status_code=400,
                            detail=f"上传失败：{exc.__class__.__name__}: {exc}") from exc

    if written == 0:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail="上传内容为空")

    entries = logpull.archive_entries(dest)
    job = storage.add_log_pull_job({
        "id": job_id,
        "name": f"推送 {host}",
        "host": host,
        "os_family": kind if kind in ("linux", "windows") else "auto",
        "transport": "push",
        "transport_used": "push",
        "sources": [],
        "limits": {},
        "status": "ok",
        "message": f"推送上传 {filename}（{written} 字节）",
        "files": entries,
        "total_bytes": written,
        "file_count": len(entries),
        "archive": str(dest),
        "finished_at": _now(),
    })
    log.info("收到推送日志包：%s ← %s（%d 字节，%d 个条目）",
             job_id, host, written, len(entries))
    return {"ok": True, "job": job}


def _archive_entries(path: Path) -> list[dict[str, Any]]:
    """列出压缩包内的条目（不落盘），让前端能直接看到文件清单。"""
    entries: list[dict[str, Any]] = []
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    entries.append({"path": info.filename, "size": int(info.file_size),
                                    "source": "push", "remote": "", "mtime": 0.0})
            return entries
        if tarfile.is_tarfile(path):
            with tarfile.open(path) as tf:
                for member in tf.getmembers():
                    if not member.isfile():
                        continue
                    entries.append({"path": member.name.lstrip("./"),
                                    "size": int(member.size), "source": "push",
                                    "remote": "", "mtime": 0.0})
    except Exception as exc:  # noqa: BLE001 - 认不出的格式就当单文件
        log.debug("解析压缩包失败 %s：%s", path, exc)
    if not entries:
        entries.append({"path": path.name, "size": path.stat().st_size,
                        "source": "push", "remote": "", "mtime": 0.0})
    return entries


@router.get("/status")
async def executor_status() -> dict[str, Any]:
    return {"ok": True, **logpull.status()}


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
