"""硬件配置 / SN 报表导出接口。

流程：对指定的已入库 BMC 逐台采集 get_info() + get_inventory()，
汇总后由 report 模块生成 .xlsx，以流式响应直接返回给浏览器下载。

不走 orchestrator 的任务队列：导出需要「立即拿到文件」，任务队列是异步的，
用户得先轮询状态再另发一次下载请求，体验反而更差。采集本身仍按
config.MAX_CONCURRENCY 限流，与批量任务保持一致，避免打爆带外网。

单台失败不影响整体：失败原因写进报表的备注列，让台账能看出哪些机器没采到。
"""

from __future__ import annotations

import asyncio
import io
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ... import config, hardware, report as report_svc, storage
from ...adapters.base import NotSupported
from ...adapters.redfish import _brief
from ._common import open_adapter

router = APIRouter()


@router.get("/bmcs/{bmc_id}/hardware/export")
async def export_hardware_detail(bmc_id: str) -> StreamingResponse:
    """导出单台服务器完整硬件详情 Excel。"""
    record = storage.get_bmc(bmc_id)
    if not record:
        raise HTTPException(status_code=404, detail="BMC 不存在")
    collected = await _collect_one(record)
    if not collected.get("ok"):
        raise HTTPException(status_code=502, detail=collected.get("error") or "硬件详情采集失败")
    normalized = hardware.normalize_hardware(collected.get("info") or {}, collected.get("inventory") or {})
    collected["inventory"]["controllers"] = normalized["raid_controllers"]
    collected["inventory"]["gpus"] = normalized["gpus"]
    data = report_svc.hardware_detail_workbook_bytes(collected)
    filename = report_svc.hardware_detail_filename(collected)
    return StreamingResponse(
        io.BytesIO(data),
        media_type=report_svc.XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": (
            f"attachment; filename=hardware-detail.xlsx; "
            f"filename*=UTF-8''{_quote(filename)}"
        )},
    )


class ExportRequest(BaseModel):
    """导出请求：bmc_ids 为空表示导出全部已入库服务器。"""
    bmc_ids: list[str] = []
    # True 时在报表目录留一份归档；默认只回传下载，不在服务器堆文件
    archive: bool = False


@router.post("/reports/export")
async def export_hardware_report(req: ExportRequest) -> Any:
    """采集硬件配置与 SN，返回 .xlsx 报表文件流。"""
    records = await _collect_records(req.bmc_ids)
    if not records:
        raise HTTPException(
            status_code=400,
            detail="没有可导出的服务器：请先在「总览页」扫描入库或新增 BMC",
        )

    try:
        data = report_svc.workbook_bytes(records)
    except Exception as exc:  # noqa: BLE001
        # 报表生成失败属于服务端问题，明确报 500 而非让前端收到损坏文件
        raise HTTPException(
            status_code=500, detail=f"报表生成失败：{exc.__class__.__name__}: {_brief(exc)}"
        ) from exc

    filename = (report_svc.serial_report_filename(records[0])
                if len(records) == 1 else report_svc.report_filename())
    archive_error = ""
    if req.archive:
        try:
            config.REPORT_DIR.mkdir(parents=True, exist_ok=True)
            (config.REPORT_DIR / filename).write_bytes(data)
        except OSError as exc:
            # 归档失败不影响用户拿到报表，仅在响应头标注原因
            archive_error = f"{exc.__class__.__name__}: {exc}"

    headers = {
        # 文件名含中文，按 RFC 5987 同时给出 ASCII 兜底名，避免部分浏览器乱码
        "Content-Disposition": (
            f"attachment; filename=hardware-report.xlsx; "
            f"filename*=UTF-8''{_quote(filename)}"
        ),
        "X-Report-Servers": str(len(records)),
        "X-Report-Succeeded": str(sum(1 for r in records if r.get("ok"))),
    }
    if archive_error:
        headers["X-Report-Archive-Error"] = archive_error

    return StreamingResponse(
        io.BytesIO(data),
        media_type=report_svc.XLSX_MEDIA_TYPE,
        headers=headers,
    )


def _quote(name: str) -> str:
    """RFC 5987 百分号编码（用于 filename*）。"""
    from urllib.parse import quote

    return quote(name, safe="")


async def _collect_records(bmc_ids: list[str]) -> list[dict[str, Any]]:
    """逐台采集硬件信息，返回报表记录列表。

    单台的任何异常（认证失败、设备下电、接口不支持、超时）都被收敛成
    ok=False + error 文本，不向上抛，保证整批导出不会因一台设备中断。
    """
    all_recs = storage.list_bmcs()
    if bmc_ids:
        wanted = set(bmc_ids)
        targets = [r for r in all_recs if r["id"] in wanted]
        # 传入的 id 若不存在，直接报 404，避免用户以为"导出成功了却少了几台"
        missing = wanted - {r["id"] for r in targets}
        if missing:
            raise HTTPException(
                status_code=404,
                detail=f"以下 BMC 不存在：{', '.join(sorted(missing))}",
            )
    else:
        targets = all_recs

    if not targets:
        return []

    sem = asyncio.Semaphore(config.MAX_CONCURRENCY)

    async def one(rec: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            return await _collect_one(rec)

    return list(await asyncio.gather(*(one(r) for r in targets)))


async def _collect_one(rec: dict[str, Any]) -> dict[str, Any]:
    """采集单台：info + inventory，失败则只带错误文本。"""
    base = {
        "bmc_id": rec["id"],
        "name": rec.get("name") or "",
        "host": rec.get("host") or "",
        "vendor": rec.get("vendor") or "",
    }
    adapter = None
    try:
        # open_adapter 内部按厂商默认凭据回退；连接失败会抛 HTTPException
        adapter = await open_adapter(rec)
        info = await asyncio.wait_for(
            adapter.get_info(), timeout=config.EXPORT_COLLECT_TIMEOUT
        )
        try:
            inventory = await asyncio.wait_for(
                adapter.get_inventory(), timeout=config.EXPORT_COLLECT_TIMEOUT
            )
        except NotSupported as exc:
            # 库存接口不支持不算整机失败：SN 与机型仍是有价值的台账信息
            inventory = {"warnings": [f"库存采集不支持：{exc.hint or exc}"]}
        return {**base, "ok": True, "info": info or {}, "inventory": inventory or {}}
    except HTTPException as exc:
        return {**base, "ok": False, "error": str(exc.detail)}
    except asyncio.TimeoutError:
        return {**base, "ok": False, "error": f"采集超时（>{int(config.EXPORT_COLLECT_TIMEOUT)}s）"}
    except Exception as exc:  # noqa: BLE001
        return {**base, "ok": False, "error": f"{exc.__class__.__name__}: {_brief(exc)}"}
    finally:
        if adapter is not None:
            try:
                await adapter.close()
            except Exception:  # noqa: BLE001
                # 关闭失败不影响采集结果，吞掉以免掩盖真正的原因
                pass


@router.get("/reports")
async def list_reports() -> dict[str, Any]:
    """列出已归档的报表文件（archive=True 导出时产生）。"""
    out: list[dict[str, Any]] = []
    d = config.REPORT_DIR
    if d.is_dir():
        for f in sorted(d.glob("*.xlsx"), key=lambda p: p.stat().st_mtime, reverse=True):
            st = f.stat()
            out.append({
                "name": f.name,
                "size": st.st_size,
                "size_kb": round(st.st_size / 1024, 1),
                "modified": int(st.st_mtime),
            })
    return {"count": len(out), "dir": str(d), "reports": out}
