"""虚拟媒体用的 ISO 文件服务（挂到根路径，不是 /api 前缀）。"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, UploadFile, File

from ... import config, media as media_svc
from ... import imagelib, iso_upload

router = APIRouter()

# 上传分块大小：1 MiB，流式写入避免大 ISO 撑爆内存
_UPLOAD_CHUNK = 1024 * 1024


def _safe_iso_name(filename: str | None) -> str:
    """清洗上传文件名，防目录穿越。仅保留 basename 且必须是 .iso/.img。"""
    raw = (filename or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="文件名不能为空")
    name = Path(raw).name          # 去掉任何目录部分
    if name != raw and ("\\" in raw or "/" in raw):
        # 原始名带路径分隔符 → 疑似穿越，拒绝而非静默改写
        raise HTTPException(status_code=400, detail=f"非法文件名（含路径）：{raw}")
    if not name or name in (".", ".."):
        raise HTTPException(status_code=400, detail=f"非法文件名：{raw}")
    if Path(name).suffix.lower() not in (".iso", ".img"):
        raise HTTPException(status_code=400, detail=f"仅支持 .iso / .img 文件：{name}")
    return name


def _dedup_target(iso_root: Path, name: str) -> Path:
    """在 ISO 目录内为同名文件生成不冲突的目标路径（_1/_2…）。"""
    dst = iso_root / name
    if not dst.exists():
        return dst
    stem, suffix = Path(name).stem, Path(name).suffix
    counter = 1
    while dst.exists():
        dst = iso_root / f"{stem}_{counter}{suffix}"
        counter += 1
    return dst


@router.post("/media/iso/uploads")
async def create_iso_upload(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": True, **iso_upload.create_upload(
            str((payload or {}).get("filename") or ""),
            int((payload or {}).get("size") or 0),
            int((payload or {}).get("iso_id") or 0),
        )}
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/media/iso/uploads/{upload_id}")
async def get_iso_upload(upload_id: str) -> dict[str, Any]:
    try:
        return {"ok": True, **iso_upload.get_upload(upload_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/media/iso/uploads/{upload_id}")
async def append_iso_upload(upload_id: str, request: Request) -> dict[str, Any]:
    try:
        offset = int(request.headers.get("upload-offset") or request.headers.get("Upload-Offset") or 0)
        import time
        read_started = time.perf_counter()
        data = await request.body()
        read_seconds = time.perf_counter() - read_started
        return {"ok": True, **iso_upload.append_chunk(upload_id, offset, data, read_seconds)}
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/media/iso/uploads/{upload_id}/complete")
async def complete_iso_upload(upload_id: str, background_tasks: BackgroundTasks) -> dict[str, Any]:
    try:
        result = iso_upload.complete_upload(upload_id)
        background_tasks.add_task(imagelib.validate_iso_record, int(result["iso_id"]))
        return {"ok": True, **result}
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/media/iso/uploads/{upload_id}/pause")
async def pause_iso_upload(upload_id: str) -> dict[str, Any]:
    try:
        return {"ok": True, **iso_upload.pause_upload(upload_id)}
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/media/iso/uploads/{upload_id}/resume")
async def resume_iso_upload(upload_id: str) -> dict[str, Any]:
    try:
        return {"ok": True, **iso_upload.resume_upload(upload_id)}
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/media/iso/uploads/{upload_id}")
async def cancel_iso_upload(upload_id: str) -> dict[str, Any]:
    try:
        return {"ok": True, **iso_upload.cancel_upload(upload_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.api_route("/media/iso/{name}", methods=["GET", "HEAD"])
async def serve_iso(name: str, request: Request) -> Any:
    """把 ISO 目录下的文件提供给 BMC / 安装器拉取（虚拟媒体、inst.repo）。

    仅允许 ISO 目录内的文件，取 basename 防路径穿越。
    ISO 目录可通过媒体配置动态设置。

    **必须支持 HEAD**：dracut 的 ``inst.repo`` 处理逻辑先用 HEAD 判断这个 URL
    是"一个文件"还是"一个目录"。FastAPI 的 ``@router.get`` 只注册 GET，
    HEAD 会落到默认 404——于是 dracut 认为 ISO 不是文件，转而按目录去探
    ``<iso>/.treeinfo`` / ``<iso>/LiveOS/squashfs.img``，全部 404，
    最后报 ``failed to fetch stage2 from ...iso`` 并掉进 emergency shell。
    openEuler 24.03 现场就是这个表现。
    """
    from fastapi.responses import FileResponse

    safe = Path(name).name
    iso_dir = media_svc.iso_dir().resolve()
    from ... import imagelib
    from ...imaging import iso_catalog
    record = iso_catalog.ISOCatalog().get_by_filename(safe)
    meta = imagelib.iso_metadata(record.id) if record else {}
    if meta.get("source_path"):
        iso = Path(meta["source_path"]).expanduser().resolve()
    else:
        iso = (iso_dir / safe).resolve()
        try:
            iso.relative_to(iso_dir)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="镜像不存在") from exc
    if not iso.is_file():
        raise HTTPException(status_code=404, detail="镜像不存在")
    return FileResponse(
        iso,
        media_type="application/octet-stream",
        filename=safe,
    )


@router.post("/media/iso/upload")
async def upload_iso(file: UploadFile = File(...)) -> dict[str, Any]:
    """上传本地 ISO 到 ISO 服务目录，返回可供 BMC 拉取的 URL。

    - 流式写入（1 MiB 分块），不把整包读进内存
    - 文件名清洗 + 落盘后二次校验，防目录穿越
    - 写盘前查磁盘剩余空间，超限/空间不足则拒绝
    - 写盘异常时清理半成品文件
    """
    name = _safe_iso_name(file.filename)
    iso_root = media_svc.iso_dir().resolve()
    iso_root.mkdir(parents=True, exist_ok=True)

    max_bytes = int(config.ISO_UPLOAD_MAX_GB * 1024 ** 3)

    # 声明大小预检（客户端可能不发 Content-Length，故仅作快速拦截，实际以写入字节数为准）
    declared = file.size
    if declared and declared > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"镜像过大：{declared / 1024 ** 3:.2f}GB 超过上限 {config.ISO_UPLOAD_MAX_GB}GB",
        )

    # 磁盘剩余空间预检
    usage = shutil.disk_usage(str(iso_root))
    reserve = max(max_bytes, 1024 ** 3)
    if usage.free <= reserve:
        raise HTTPException(
            status_code=507,
            detail=f"ISO 目录所在磁盘剩余空间不足（{usage.free / 1024 ** 3:.2f}GB）",
        )

    dst = _dedup_target(iso_root, name)
    written = 0
    try:
        with open(dst, "wb") as out:
            while True:
                chunk = await file.read(_UPLOAD_CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"镜像超过上限 {config.ISO_UPLOAD_MAX_GB}GB，已中止",
                    )
                out.write(chunk)
    except BaseException:
        # 任何异常（含超限、磁盘满、客户端断开）都清理半成品
        try:
            dst.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        await file.close()

    # 落盘后二次校验：确保最终路径仍在 ISO 目录内（防符号链接/竞态）
    real = dst.resolve()
    try:
        real.relative_to(iso_root)
    except ValueError as exc:
        dst.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="落盘路径越界，已拒绝") from exc

    size = real.stat().st_size
    return {
        "name": real.name,
        "path": str(real),
        "url": media_svc.iso_url(real.name),
        "size": size,
        "size_gb": round(size / 1024 ** 3, 2),
    }
