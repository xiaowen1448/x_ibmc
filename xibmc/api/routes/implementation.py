"""实施信息表：Excel 导入导出、Word/Excel 附件预览。"""

from __future__ import annotations

import io
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from ... import config, storage
from ...hardware_import import parse_hardware_workbook

router = APIRouter(prefix="/implementation", tags=["implementation"])

FIELDS = [
    ("project_name", "项目名称"),
    ("customer_name", "客户名称"),
    ("device_model", "设备型号"),
    ("serial_number", "序列号"),
    ("os_version", "操作系统"),
    ("implementation_type", "实施类型"),
    ("status", "状态"),
    ("owner", "负责人"),
    ("implemented_at", "实施日期"),
    ("notes", "备注"),
]


def _clean_row(row: dict[str, Any]) -> dict[str, Any]:
    cleaned = {key: str(row.get(key) or "").strip() for key, _label in FIELDS}
    hardware = row.get("hardware")
    if isinstance(hardware, dict) and hardware:
        cleaned["hardware"] = hardware
    return cleaned


@router.get("/records")
async def list_records(keyword: str = "", limit: int = 500) -> dict[str, Any]:
    return {"ok": True, "items": storage.list_implementation_records(keyword, limit)}


@router.get("/records/{record_id}")
async def get_record(record_id: str) -> dict[str, Any]:
    record = storage.get_implementation_record(record_id)
    if not record:
        raise HTTPException(status_code=404, detail="实施记录不存在")
    return {"ok": True, "item": record}


@router.post("/records")
async def create_record(payload: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "item": storage.add_implementation_record(_clean_row(payload))}


@router.put("/records/{record_id}")
async def update_record(record_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    if not storage.get_implementation_record(record_id):
        raise HTTPException(status_code=404, detail="实施记录不存在")
    return {"ok": True, "item": storage.update_implementation_record(record_id, _clean_row(payload))}


@router.delete("/records/{record_id}")
async def delete_record(record_id: str) -> dict[str, Any]:
    if not storage.delete_implementation_record(record_id):
        raise HTTPException(status_code=404, detail="实施记录不存在")
    return {"ok": True, "deleted": record_id}


@router.post("/import/preview")
async def preview_excel(file: UploadFile = File(...)) -> dict[str, Any]:
    if Path(file.filename or "").suffix.lower() not in {".xlsx", ".xls"}:
        raise HTTPException(status_code=400, detail="仅支持 .xlsx / .xls 文件")
    raw = await file.read()
    try:
        hardware = parse_hardware_workbook(raw)
        if hardware is not None:
            summary = hardware["summary"]
            item = {key: "" for key, _label in FIELDS}
            item.update({
                "device_model": str(summary.get("model") or ""),
                "serial_number": str(summary.get("serial") or ""),
                "implementation_type": "硬件信息导入",
                "status": "已导入",
                "notes": hardware.get("title") or "",
                "hardware": hardware,
            })
            return {
                "ok": True,
                "headers": ["硬件详情", "CPU明细", "内存条明细", "硬盘明细", "GPU明细", "RAID卡明细", "网卡明细"],
                "items": [item],
                "hardware": {
                    "format": hardware["format"],
                    "summary": summary,
                    "sheets": [
                        {"name": sheet["name"], "count": len(sheet["rows"])}
                        for sheet in hardware["sheets"]
                    ],
                },
            }
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        sheet = workbook[workbook.sheetnames[0]]
        rows = list(sheet.iter_rows(values_only=True))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Excel 解析失败：{exc}") from exc
    if not rows:
        raise HTTPException(status_code=400, detail="Excel 内容为空")
    headers = [str(value or "").strip() for value in rows[0]]
    index = {label: position for position, label in enumerate(headers)}
    items: list[dict[str, str]] = []
    for values in rows[1:]:
        if not any(value not in (None, "") for value in values):
            continue
        items.append({
            key: str(values[index[label]] or "").strip() if label in index and index[label] < len(values) else ""
            for key, label in FIELDS
        })
    return {"ok": True, "headers": headers, "items": items}


@router.post("/import/save")
async def save_excel(payload: dict[str, Any]) -> dict[str, Any]:
    rows = payload.get("items") or []
    if not isinstance(rows, list) or not rows:
        raise HTTPException(status_code=400, detail="没有可保存的数据")
    saved = [storage.add_implementation_record(_clean_row(row)) for row in rows if isinstance(row, dict)]
    return {"ok": True, "count": len(saved), "items": saved}


@router.get("/export.xlsx")
async def export_excel() -> FileResponse:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "实施信息表"
    sheet.append([label for _key, label in FIELDS])
    for record in storage.list_implementation_records(limit=2000):
        sheet.append([record.get(key, "") for key, _label in FIELDS])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2563EB")
    for column in range(1, len(FIELDS) + 1):
        max_len = max(len(str(sheet.cell(row=row, column=column).value or "")) for row in range(1, sheet.max_row + 1))
        sheet.column_dimensions[get_column_letter(column)].width = min(max(max_len + 2, 12), 42)
    sheet.freeze_panes = "A2"
    target = config.IMPLEMENTATION_DIR / f"实施信息表-{uuid.uuid4().hex[:8]}.xlsx"
    workbook.save(target)
    return FileResponse(target, filename=target.name)


@router.post("/records/{record_id}/files")
async def upload_record_file(record_id: str, kind: str, file: UploadFile = File(...)) -> dict[str, Any]:
    record = storage.get_implementation_record(record_id)
    if not record:
        raise HTTPException(status_code=404, detail="实施记录不存在")
    if kind not in {"word", "excel"}:
        raise HTTPException(status_code=400, detail="kind 只能是 word 或 excel")
    allowed = {".doc", ".docx"} if kind == "word" else {".xlsx", ".xls"}
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in allowed:
        raise HTTPException(status_code=400, detail="文件类型与附件类别不匹配")
    target_dir = config.IMPLEMENTATION_DIR / record_id
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{kind}-{uuid.uuid4().hex}{suffix}"
    size = 0
    with open(target, "wb") as fh:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > 32 * 1024 * 1024:
                target.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="附件不能超过 32 MB")
            fh.write(chunk)
    attachments = dict(record.get("attachments") or {})
    attachments[kind] = {
        "name": Path(file.filename or target.name).name,
        "size": size,
        "path": str(target.relative_to(config.IMPLEMENTATION_DIR)).replace("\\", "/"),
        "url": f"/api/implementation/files/{target.relative_to(config.IMPLEMENTATION_DIR).as_posix()}",
    }
    storage.update_implementation_record(record_id, {"attachments": attachments})
    return {"ok": True, "attachments": attachments}


def _word_text(path: Path) -> str:
    from docx import Document

    document = Document(path)
    lines = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(lines)


def _excel_preview(path: Path) -> list[dict[str, Any]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheets = []
    for sheet in workbook.worksheets:
        rows = [list(row) for row in sheet.iter_rows(values_only=True)]
        sheets.append({"name": sheet.title, "rows": rows[:200], "total_rows": len(rows)})
    return sheets


@router.get("/records/{record_id}/preview")
async def preview_record_files(record_id: str) -> dict[str, Any]:
    record = storage.get_implementation_record(record_id)
    if not record:
        raise HTTPException(status_code=404, detail="实施记录不存在")
    result: dict[str, Any] = {"ok": True, "word": "", "excel": []}
    attachments = record.get("attachments") or {}
    for kind in ("word", "excel"):
        item = attachments.get(kind)
        if not item:
            continue
        path = (config.IMPLEMENTATION_DIR / item["path"]).resolve()
        try:
            path.relative_to(config.IMPLEMENTATION_DIR.resolve())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="附件路径非法") from exc
        if not path.is_file():
            continue
        if kind == "word":
            result["word"] = _word_text(path)
        else:
            result["excel"] = _excel_preview(path)
    return result


@router.get("/files/{path:path}")
async def serve_file(path: str) -> FileResponse:
    root = config.IMPLEMENTATION_DIR.resolve()
    target = (root / path).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="文件不存在") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(target, filename=target.name)
