"""解析硬件详情 Excel，供实施信息表批量导入。"""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from typing import Any

from openpyxl import load_workbook

_SENSITIVE = re.compile(r"password|passwd|secret|token|credential", re.IGNORECASE)
_MAX_ROWS_PER_SHEET = 2000


def _safe_value(value: Any, key: str = "") -> Any:
    if _SENSITIVE.search(key):
        return "***" if value not in (None, "") else ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _sheet_rows(sheet: Any, header_row: int = 1) -> tuple[list[str], list[dict[str, Any]]]:
    headers = [str(value or "").strip() for value in next(sheet.iter_rows(min_row=header_row, max_row=header_row, values_only=True))]
    rows: list[dict[str, Any]] = []
    for values in sheet.iter_rows(min_row=header_row + 1, max_col=len(headers), values_only=True):
        if not any(value not in (None, "") for value in values):
            continue
        rows.append({
            header: _safe_value(value, header)
            for header, value in zip(headers, values) if header
        })
        if len(rows) >= _MAX_ROWS_PER_SHEET:
            break
    return headers, rows


def parse_hardware_workbook(raw: bytes) -> dict[str, Any] | None:
    """识别硬件详情工作簿；不是该格式时返回 None。"""
    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    if "硬件详情" not in workbook.sheetnames:
        return None

    summary_sheet = workbook["硬件详情"]
    title = str(summary_sheet.cell(1, 1).value or "")
    headers, summary_rows = _sheet_rows(summary_sheet, header_row=2)
    summary_values = summary_rows[0] if summary_rows else {}
    model_match = re.search(r"机型\s*([^，,；;]+)", title)
    serial_match = re.search(r"序列号\s*([^，,；;）)]+)", title)

    sheets: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for sheet in workbook.worksheets:
        if sheet.title in {"硬件详情", "说明"}:
            continue
        header_row = 1
        sheet_headers, rows = _sheet_rows(sheet, header_row=header_row)
        if not sheet_headers or not any(sheet_headers):
            continue
        if sheet.title == "iBMC配置":
            for row in rows:
                if _SENSITIVE.search(str(row.get("配置项") or "")):
                    row["值"] = "***"
        sheets.append({"name": sheet.title, "headers": sheet_headers, "rows": rows})
        counts[sheet.title] = len(rows)

    memory_rows = next((sheet["rows"] for sheet in sheets if sheet["name"] == "内存条明细"), [])
    memory_gb = sum(
        float(row.get("容量(GB)") or 0)
        for row in memory_rows
        if isinstance(row.get("容量(GB)"), (int, float))
    )

    return {
        "format": "hardware_detail",
        "title": title,
        "summary": {
            "model": (model_match.group(1).strip() if model_match else "") or summary_values.get("设备型号") or summary_values.get("产品名称") or "",
            "serial": (serial_match.group(1).strip() if serial_match else "") or summary_values.get("设备SN") or summary_values.get("序列号") or "",
            "host": summary_values.get("iBMC IP") or summary_values.get("iBMC IPv4") or "",
            "cpu_count": counts.get("CPU明细", summary_values.get("CPU 数量") or 0),
            "memory_gb": memory_gb or summary_values.get("总内存(GB)") or summary_values.get("内存总量(GB)") or "",
            "disk_count": counts.get("硬盘明细", summary_values.get("硬盘数量") or 0),
            "gpu_count": counts.get("GPU明细", summary_values.get("GPU 数量") or 0),
            "counts": counts,
        },
        "fields": summary_values,
        "sheets": sheets,
    }
