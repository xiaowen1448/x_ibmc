"""售后技术支持案例（``/api/support``）。

录入格式固定五列：**日志 / 机型 / 系统版本 / 故障原因 / 解决**。
查询页用一个关键字在五列里全匹配（运维记不清该去哪列搜），机型与系统版本
另外给精确筛选项；两者可叠加。

全部落本地 SQLite（``support_cases`` 表），不依赖外部服务。
"""

from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from ... import config, storage

router = APIRouter(prefix="/support", tags=["support"])
log = logging.getLogger("xibmc.api.routes.support")

# 五列的写入长度上限：日志/解决过程可以很长，但要有个上限防止把整个
# 几十 MB 的 dmesg 粘进来把 SQLite 和接口响应拖死。
_MAX_LEN = {
    "log_text": 200_000,
    "fault_cause": 20_000,
    "resolution": 200_000,
    "machine_model": 120,
    "os_version": 120,
}
# 必填列：日志、故障原因、解决。机型/系统版本允许空（现场可能还不知道）。
_REQUIRED = ("log_text", "fault_cause", "resolution")


def _safe_html(value: str) -> str:
    text = re.sub(r"(?is)<(script|style|iframe|object|embed)[^>]*>.*?</\1>", "", value)
    text = re.sub(r"(?i)\s+on[a-z]+\s*=\s*['\"][^'\"]*['\"]", "", text)
    text = re.sub(r"(?i)javascript:", "", text)
    return text


def _clean(payload: dict[str, Any], *, partial: bool) -> dict[str, Any]:
    """校验并清洗入参；``partial=True`` 时只校验出现的键（更新用）。"""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    out: dict[str, Any] = {}
    for key, limit in _MAX_LEN.items():
        if key not in payload:
            continue
        value = payload.get(key)
        value = "" if value is None else str(value)
        if len(value) > limit:
            raise HTTPException(
                status_code=400,
                detail=f"{key} 长度超过上限（{limit} 字符）")
        out[key] = value
        if key == "resolution":
            out[key] = _safe_html(value)
    if partial:
        return out
    for key in _REQUIRED:
        if not str(payload.get(key) or "").strip():
            raise HTTPException(status_code=400, detail=f"{key} 不能为空")
    return out


@router.get("/cases")
async def list_cases(
    keyword: str = "",
    machine_model: str = "",
    os_version: str = "",
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """案例查询：关键字 + 机型 / 系统版本筛选，按更新时间倒序。"""
    result = storage.list_support_cases(
        keyword=keyword, machine_model=machine_model, os_version=os_version,
        limit=limit, offset=offset)
    return {"ok": True, **result}


@router.get("/cases/filters")
async def case_filters() -> dict[str, Any]:
    """筛选项：库里已出现过的机型 / 系统版本。"""
    return {"ok": True, **storage.support_case_filters()}


@router.get("/cases/{case_id}")
async def get_case(case_id: str) -> dict[str, Any]:
    item = storage.get_support_case(case_id)
    if not item:
        raise HTTPException(status_code=404, detail="案例不存在")
    return {"ok": True, "item": item}


@router.post("/cases")
async def create_case(payload: dict[str, Any]) -> dict[str, Any]:
    """录入案例：日志 / 机型 / 系统版本 / 故障原因 / 解决。"""
    data = _clean(payload, partial=False)
    return {"ok": True, "item": storage.add_support_case(data)}


@router.put("/cases/{case_id}")
async def update_case(case_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """修改案例：只更新传了的字段。"""
    data = _clean(payload, partial=True)
    if not data:
        raise HTTPException(status_code=400, detail="没有要更新的字段")
    item = storage.update_support_case(case_id, data)
    if not item:
        raise HTTPException(status_code=404, detail="案例不存在")
    return {"ok": True, "item": item}


@router.delete("/cases/{case_id}")
async def delete_case(case_id: str) -> dict[str, Any]:
    if not storage.delete_support_case(case_id):
        raise HTTPException(status_code=404, detail="案例不存在")
    return {"ok": True, "deleted": case_id}


def _safe_suffix(filename: str, allowed: set[str]) -> str:
    suffix = Path(filename or "").suffix.lower()
    if suffix not in allowed:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型：{suffix or '未知'}")
    return suffix


@router.post("/cases/{case_id}/attachments")
async def upload_case_attachments(
    case_id: str,
    files: list[UploadFile] = File(...),
) -> dict[str, Any]:
    case = storage.get_support_case(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="案例不存在")
    target_dir = config.SUPPORT_DIR / "cases" / case_id
    target_dir.mkdir(parents=True, exist_ok=True)
    attachments = list(case.get("attachments") or [])
    for upload in files:
        suffix = _safe_suffix(upload.filename or "", {".doc", ".docx"})
        name = Path(upload.filename or f"attachment{suffix}").name
        stored_name = f"{uuid.uuid4().hex}{suffix}"
        target = target_dir / stored_name
        size = 0
        with open(target, "wb") as fh:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > 32 * 1024 * 1024:
                    target.unlink(missing_ok=True)
                    raise HTTPException(status_code=413, detail="单个附件不能超过 32 MB")
                fh.write(chunk)
        relative = str(target.relative_to(config.SUPPORT_DIR)).replace("\\", "/")
        attachments.append({
            "name": name,
            "size": size,
            "path": relative,
            "url": f"/api/support/files/{relative}",
        })
    storage.update_support_case(case_id, {"attachments": attachments})
    return {"ok": True, "attachments": attachments}


@router.post("/images")
async def upload_editor_image(file: UploadFile = File(...)) -> dict[str, Any]:
    suffix = _safe_suffix(file.filename or "", {".png", ".jpg", ".jpeg", ".gif", ".webp"})
    target_dir = config.SUPPORT_DIR / "images"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{uuid.uuid4().hex}{suffix}"
    size = 0
    with open(target, "wb") as fh:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > 8 * 1024 * 1024:
                target.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="图片不能超过 8 MB")
            fh.write(chunk)
    relative = str(target.relative_to(config.SUPPORT_DIR)).replace("\\", "/")
    return {"ok": True, "url": f"/api/support/files/{relative}"}


@router.get("/files/{path:path}")
async def serve_support_file(path: str) -> FileResponse:
    root = config.SUPPORT_DIR.resolve()
    target = (root / path).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="文件不存在") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(target, filename=target.name)
