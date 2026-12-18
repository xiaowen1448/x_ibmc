"""存储测试图表数据、SVG 与 Excel 图表导出。"""

from __future__ import annotations

import html
from typing import Any

from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

CHART_LIST = [
    {"id": "C01", "title": "核心性能总览", "type": "指标卡片", "content": "BW、IOPS、延迟、错误数"},
    {"id": "C02", "title": "不同场景性能对比", "type": "分组柱状图", "content": "顺序/随机、读/写性能"},
    {"id": "C03", "title": "队列深度-QD 性能曲线", "type": "折线图", "content": "IOPS、BW 随 QD 变化"},
    {"id": "C04", "title": "队列深度-延迟曲线", "type": "折线图", "content": "平均/P99 延迟随 QD 变化"},
]

_COLORS = ["#1677ff", "#52c41a", "#fa8c16", "#722ed1", "#13c2c2", "#eb2f96"]


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _short_label(value: Any) -> str:
    label = str(value or "")
    replacements = {
        "顺序读取": "顺序读",
        "顺序写入": "顺序写",
        "4K 随机读取 QD1": "4K 随机读 QD1",
        "4K 随机写入 QD1": "4K 随机写 QD1",
        "4K 随机读取高队列": "4K 随机读高队列",
        "4K 随机写入高队列": "4K 随机写高队列",
        "4K 混合随机读写 70/30": "混合 70/30",
        "4K 混合随机读写 50/50": "混合 50/50",
        "4K 混合随机读写 30/70": "混合 30/70",
        "持续写入（SLC Cache 耗尽后）": "持续写",
        "长时间混合负载稳定性": "稳定性",
    }
    return replacements.get(label, label)


def build_chart_data(storage_report: dict[str, Any] | None) -> dict[str, Any]:
    report = storage_report or {}
    results = report.get("results") or {}
    suite = report.get("as_ssd") or {}
    summary = suite.get("summary") or {}
    tests = suite.get("tests") or []
    c01 = [
        {"label": "顺序读带宽", "value": _number(summary.get("seq_read_mib_s", results.get("read_bandwidth_mib_s"))), "unit": "MiB/s"},
        {"label": "顺序写带宽", "value": _number(summary.get("seq_write_mib_s", results.get("write_bandwidth_mib_s"))), "unit": "MiB/s"},
        {"label": "随机读 IOPS", "value": _number(summary.get("random_read_iops", results.get("read_iops"))), "unit": "IOPS"},
        {"label": "随机写 IOPS", "value": _number(summary.get("random_write_iops", results.get("write_iops"))), "unit": "IOPS"},
        {"label": "综合负载带宽", "value": _number(summary.get("combined_bandwidth_mib_s")), "unit": "MiB/s"},
        {"label": "综合负载 IOPS", "value": _number(summary.get("combined_iops")), "unit": "IOPS"},
        {"label": "平均延迟", "value": _number(summary.get("access_time_ms", results.get("avg_latency_ms"))), "unit": "ms"},
        {"label": "P99 延迟", "value": _number(summary.get("max_p99_latency_ms", results.get("p99_latency_ms"))), "unit": "ms"},
        {"label": "P99.9 延迟", "value": _number(summary.get("max_p999_latency_ms", results.get("p999_latency_ms"))), "unit": "ms"},
        {"label": "错误数", "value": _number(summary.get("total_errors", results.get("errors"))), "unit": ""},
    ]
    comparison = [test for test in tests if not str(test.get("name") or "").startswith(("qd-", "jobs-"))]
    c02 = {
        "categories": [_short_label(test.get("label")) for test in comparison],
        "bandwidth": [_number(test.get("bandwidth_mib_s")) for test in comparison],
        "iops": [_number(test.get("iops")) for test in comparison],
    }
    qd_tests = sorted(
        [test for test in tests if str(test.get("name") or "").startswith(("qd-read-", "qd-write-"))],
        key=lambda item: (_number(item.get("iodepth")), str(item.get("name") or "")),
    )
    read_qd = [test for test in qd_tests if str(test.get("name") or "").startswith("qd-read-")]
    write_qd = [test for test in qd_tests if str(test.get("name") or "").startswith("qd-write-")]
    depths = sorted({_number(test.get("iodepth")) for test in qd_tests})
    read_by_depth = {_number(test.get("iodepth")): test for test in read_qd}
    write_by_depth = {_number(test.get("iodepth")): test for test in write_qd}
    c03 = {
        "depths": depths,
        "read_iops": [_number((read_by_depth.get(depth) or {}).get("iops")) for depth in depths],
        "write_iops": [_number((write_by_depth.get(depth) or {}).get("iops")) for depth in depths],
        "read_bandwidth": [_number((read_by_depth.get(depth) or {}).get("bandwidth_mib_s")) for depth in depths],
        "write_bandwidth": [_number((write_by_depth.get(depth) or {}).get("bandwidth_mib_s")) for depth in depths],
    }
    c04 = {
        "depths": depths,
        "read_avg": [_number((read_by_depth.get(depth) or {}).get("avg_latency_ms")) for depth in depths],
        "read_p99": [_number((read_by_depth.get(depth) or {}).get("p99_latency_ms")) for depth in depths],
        "write_avg": [_number((write_by_depth.get(depth) or {}).get("avg_latency_ms")) for depth in depths],
        "write_p99": [_number((write_by_depth.get(depth) or {}).get("p99_latency_ms")) for depth in depths],
    }
    return {"charts": CHART_LIST, "c01": c01, "c02": c02, "c03": c03, "c04": c04}


def _format_value(value: Any) -> str:
    number = _number(value)
    if number == int(number):
        return str(int(number))
    return f"{number:.2f}".rstrip("0").rstrip(".")


def _svg_line(title: str, labels: list[str], series: list[dict[str, Any]], y_title: str) -> str:
    width, height = 880, 360
    left, right, top, bottom = 78, 24, 58, 64
    plot_width, plot_height = width - left - right, height - top - bottom
    values = [_number(value) for item in series for value in item["values"]]
    max_value = max(values, default=0) * 1.15 or 1
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}">']
    parts.append(f'<text x="{left}" y="28" font-size="18" font-weight="600" fill="#1f2937">{html.escape(title)}</text>')
    for index in range(6):
        ratio = index / 5
        y = top + plot_height * ratio
        value = max_value * (1 - ratio)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" stroke="#e5e7eb" />')
        parts.append(f'<text x="{left - 10}" y="{y + 4:.1f}" text-anchor="end" font-size="11" fill="#6b7280">{_format_value(value)}</text>')
    parts.append(f'<text x="18" y="{top + plot_height / 2:.1f}" transform="rotate(-90 18 {top + plot_height / 2:.1f})" text-anchor="middle" font-size="12" fill="#374151">{html.escape(y_title)}</text>')
    count = max(1, len(labels))
    for index, label in enumerate(labels):
        x = left + (index + 0.5) * plot_width / count
        parts.append(f'<text x="{x:.1f}" y="{height - 30}" text-anchor="middle" font-size="11" fill="#6b7280">{html.escape(label)}</text>')
    legend_x = left
    for item in series:
        color = item.get("color") or _COLORS[0]
        parts.append(f'<line x1="{legend_x}" y1="46" x2="{legend_x + 22}" y2="46" stroke="{color}" stroke-width="3" {("stroke-dasharray=" + chr(34) + "6 4" + chr(34)) if item.get("dashed") else ""} />')
        parts.append(f'<text x="{legend_x + 28}" y="50" font-size="11" fill="#374151">{html.escape(item["label"])}</text>')
        legend_x += 150
    for item in series:
        color = item.get("color") or _COLORS[0]
        points = []
        for index, value in enumerate(item["values"]):
            x = left + (index + 0.5) * plot_width / count
            y = top + plot_height * (1 - _number(value) / max_value)
            points.append(f"{x:.1f},{y:.1f}")
        dash = ' stroke-dasharray="6 4"' if item.get("dashed") else ""
        parts.append(f'<polyline points="{" ".join(points)}" fill="none" stroke="{color}" stroke-width="3"{dash} />')
        for index, value in enumerate(item["values"]):
            x = left + (index + 0.5) * plot_width / count
            y = top + plot_height * (1 - _number(value) / max_value)
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{color}" />')
    parts.append("</svg>")
    return "".join(parts)


def _svg_bar(title: str, categories: list[str], series: list[dict[str, Any]], y_title: str) -> str:
    width, height = 880, 380
    left, right, top, bottom = 78, 24, 58, 64
    plot_width, plot_height = width - left - right, height - top - bottom
    values = [_number(value) for item in series for value in item["values"]]
    max_value = max(values, default=0) * 1.15 or 1
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}">']
    parts.append(f'<text x="{left}" y="28" font-size="18" font-weight="600" fill="#1f2937">{html.escape(title)}</text>')
    for index in range(6):
        ratio = index / 5
        y = top + plot_height * ratio
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" stroke="#e5e7eb" />')
        parts.append(f'<text x="{left - 10}" y="{y + 4:.1f}" text-anchor="end" font-size="11" fill="#6b7280">{_format_value(max_value * (1 - ratio))}</text>')
    parts.append(f'<text x="18" y="{top + plot_height / 2:.1f}" transform="rotate(-90 18 {top + plot_height / 2:.1f})" text-anchor="middle" font-size="12" fill="#374151">{html.escape(y_title)}</text>')
    count = max(1, len(categories))
    group_width = plot_width / count
    bar_width = min(34, group_width / (len(series) + 1))
    for index, category in enumerate(categories):
        center = left + group_width * (index + 0.5)
        parts.append(f'<text x="{center:.1f}" y="{height - 30}" text-anchor="middle" font-size="10" fill="#6b7280">{html.escape(category[:14])}</text>')
    legend_x = left
    for item in series:
        color = item.get("color") or _COLORS[0]
        parts.append(f'<rect x="{legend_x}" y="38" width="18" height="10" fill="{color}" />')
        parts.append(f'<text x="{legend_x + 24}" y="47" font-size="11" fill="#374151">{html.escape(item["label"])}</text>')
        legend_x += 150
    for series_index, item in enumerate(series):
        color = item.get("color") or _COLORS[series_index % len(_COLORS)]
        for index, value in enumerate(item["values"]):
            bar_height = plot_height * _number(value) / max_value
            x = left + group_width * (index + 0.5) + (series_index - (len(series) - 1) / 2) * bar_width
            y = top + plot_height - bar_height
            parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_width:.1f}" height="{bar_height:.1f}" fill="{color}" rx="2" />')
    parts.append("</svg>")
    return "".join(parts)


def render_html(storage_report: dict[str, Any] | None) -> str:
    data = build_chart_data(storage_report)
    if not storage_report:
        return ""
    cards = []
    for item in data["c01"]:
        unit = f" {item['unit']}" if item["unit"] else ""
        cards.append(f'<div class="metric-card"><div class="metric-label">{html.escape(item["label"])}</div><div class="metric-value">{_format_value(item["value"])}<small>{html.escape(unit)}</small></div></div>')
    sections = [
        '<section class="storage-charts"><h2>存储测试图表</h2><h3>C01 核心性能总览</h3><div class="metric-grid">' + "".join(cards) + "</div>",
    ]
    if data["c02"]["categories"]:
        sections.append("<h3>C02 不同场景性能对比</h3>")
        sections.append(_svg_bar("带宽对比（MiB/s）", data["c02"]["categories"], [{"label": "BW", "values": data["c02"]["bandwidth"], "color": _COLORS[0]}], "MiB/s"))
        sections.append(_svg_bar("IOPS 对比", data["c02"]["categories"], [{"label": "IOPS", "values": data["c02"]["iops"], "color": _COLORS[1]}], "IOPS"))
    if data["c03"]["depths"]:
        labels = [f"QD={_format_value(depth)}" for depth in data["c03"]["depths"]]
        sections.append("<h3>C03 队列深度-QD 性能曲线</h3>")
        sections.append(_svg_line("IOPS 随 QD 变化", labels, [
            {"label": "随机读 IOPS", "values": data["c03"]["read_iops"], "color": _COLORS[0]},
            {"label": "随机写 IOPS", "values": data["c03"]["write_iops"], "color": _COLORS[1]},
        ], "IOPS"))
        sections.append(_svg_line("带宽随 QD 变化", labels, [
            {"label": "随机读 BW", "values": data["c03"]["read_bandwidth"], "color": _COLORS[2]},
            {"label": "随机写 BW", "values": data["c03"]["write_bandwidth"], "color": _COLORS[3]},
        ], "MiB/s"))
        sections.append("<h3>C04 队列深度-延迟曲线</h3>")
        sections.append(_svg_line("平均延迟随 QD 变化", labels, [
            {"label": "读平均延迟", "values": data["c04"]["read_avg"], "color": _COLORS[0]},
            {"label": "写平均延迟", "values": data["c04"]["write_avg"], "color": _COLORS[1]},
        ], "ms"))
        sections.append(_svg_line("P99 延迟随 QD 变化", labels, [
            {"label": "读 P99", "values": data["c04"]["read_p99"], "color": _COLORS[2], "dashed": True},
            {"label": "写 P99", "values": data["c04"]["write_p99"], "color": _COLORS[3], "dashed": True},
        ], "ms"))
    sections.append("</section>")
    style = """<style>.storage-charts{margin:28px 0}.storage-charts h3{margin:22px 0 10px;font-size:16px}.storage-charts svg{width:100%;height:auto;margin:8px 0 18px;border:1px solid #e5e7eb;border-radius:8px;background:#fff}.metric-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}.metric-card{border:1px solid #e5e7eb;border-radius:8px;padding:14px;background:#f8fafc}.metric-label{color:#6b7280;font-size:12px}.metric-value{margin-top:6px;font-size:22px;font-weight:700;color:#1677ff}.metric-value small{margin-left:4px;font-size:11px;font-weight:400;color:#6b7280}@media(max-width:760px){.metric-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}</style>"""
    return style + "".join(sections)


def add_to_excel(workbook: Any, storage_report: dict[str, Any] | None) -> None:
    if not storage_report:
        return
    data = build_chart_data(storage_report)
    sheet = workbook.create_sheet("存储图表")
    sheet.sheet_view.showGridLines = False
    data_sheet = workbook.create_sheet("图表数据")
    thin = Side(style="thin", color="d9e2f3")
    sheet["A1"] = "C01 核心性能总览"
    sheet["A1"].font = Font(size=16, bold=True, color="1677FF")
    for index, item in enumerate(data["c01"]):
        column = 1 + (index % 4) * 3
        row = 3 + (index // 4) * 4
        sheet.merge_cells(start_row=row, start_column=column, end_row=row, end_column=column + 2)
        sheet.merge_cells(start_row=row + 1, start_column=column, end_row=row + 2, end_column=column + 2)
        label_cell = sheet.cell(row, column, item["label"])
        value_cell = sheet.cell(row + 1, column, f"{_format_value(item['value'])} {item['unit']}".strip())
        label_cell.font = Font(bold=True, color="374151")
        label_cell.fill = PatternFill("solid", fgColor="EAF2FF")
        label_cell.alignment = Alignment(horizontal="center", vertical="center")
        value_cell.font = Font(size=18, bold=True, color="1677FF")
        value_cell.alignment = Alignment(horizontal="center", vertical="center")
        for merged_row in sheet.iter_rows(min_row=row, max_row=row + 2, min_col=column, max_col=column + 2):
            for cell in merged_row:
                cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for column in range(1, 13):
        sheet.column_dimensions[get_column_letter(column)].width = 13

    if data["c02"]["categories"]:
        data_sheet.append(["场景", "带宽 (MiB/s)", "IOPS"])
        for category, bandwidth, iops in zip(data["c02"]["categories"], data["c02"]["bandwidth"], data["c02"]["iops"]):
            data_sheet.append([category, bandwidth, iops])
        last_row = len(data["c02"]["categories"]) + 1
        sheet["A15"] = "C02 不同场景性能对比"
        sheet["A15"].font = Font(size=14, bold=True, color="1677FF")
        for data_column, anchor, title, y_title in ((2, "A17", "带宽对比", "MiB/s"), (3, "G17", "IOPS 对比", "IOPS")):
            chart = BarChart()
            chart.type = "col"
            chart.style = 10
            chart.title = title
            chart.y_axis.title = y_title
            chart.x_axis.title = "测试场景"
            chart.height = 8
            chart.width = 15
            chart.add_data(Reference(data_sheet, min_col=data_column, min_row=1, max_row=last_row), titles_from_data=True)
            chart.set_categories(Reference(data_sheet, min_col=1, min_row=2, max_row=last_row))
            sheet.add_chart(chart, anchor)

    if data["c03"]["depths"]:
        start_col = 5
        headers = ["QD", "随机读 IOPS", "随机写 IOPS", "随机读 BW", "随机写 BW"]
        for offset, header in enumerate(headers):
            data_sheet.cell(1, start_col + offset, header)
        for row_index, depth in enumerate(data["c03"]["depths"], start=2):
            values = [depth, data["c03"]["read_iops"][row_index - 2], data["c03"]["write_iops"][row_index - 2], data["c03"]["read_bandwidth"][row_index - 2], data["c03"]["write_bandwidth"][row_index - 2]]
            for offset, value in enumerate(values):
                data_sheet.cell(row_index, start_col + offset, value)
        last_row = len(data["c03"]["depths"]) + 1
        sheet["A34"] = "C03 队列深度-QD 性能曲线"
        sheet["A34"].font = Font(size=14, bold=True, color="1677FF")
        for min_col, max_col, anchor, title, y_title in ((6, 7, "A36", "IOPS 随 QD 变化", "IOPS"), (8, 9, "G36", "带宽随 QD 变化", "MiB/s")):
            chart = LineChart()
            chart.style = 13
            chart.title = title
            chart.y_axis.title = y_title
            chart.x_axis.title = "QD"
            chart.height = 8
            chart.width = 15
            chart.add_data(Reference(data_sheet, min_col=min_col, max_col=max_col, min_row=1, max_row=last_row), titles_from_data=True)
            chart.set_categories(Reference(data_sheet, min_col=start_col, min_row=2, max_row=last_row))
            sheet.add_chart(chart, anchor)

        latency_col = 11
        latency_headers = ["QD", "读平均延迟", "写平均延迟", "读 P99", "写 P99"]
        for offset, header in enumerate(latency_headers):
            data_sheet.cell(1, latency_col + offset, header)
        for row_index, depth in enumerate(data["c03"]["depths"], start=2):
            values = [depth, data["c04"]["read_avg"][row_index - 2], data["c04"]["write_avg"][row_index - 2], data["c04"]["read_p99"][row_index - 2], data["c04"]["write_p99"][row_index - 2]]
            for offset, value in enumerate(values):
                data_sheet.cell(row_index, latency_col + offset, value)
        sheet["A53"] = "C04 队列深度-延迟曲线"
        sheet["A53"].font = Font(size=14, bold=True, color="1677FF")
        chart = LineChart()
        chart.style = 13
        chart.title = "平均 / P99 延迟随 QD 变化"
        chart.y_axis.title = "ms"
        chart.x_axis.title = "QD"
        chart.height = 9
        chart.width = 30
        chart.add_data(Reference(data_sheet, min_col=latency_col + 1, max_col=latency_col + 4, min_row=1, max_row=last_row), titles_from_data=True)
        chart.set_categories(Reference(data_sheet, min_col=latency_col, min_row=2, max_row=last_row))
        sheet.add_chart(chart, "A55")
    data_sheet.sheet_state = "hidden"
