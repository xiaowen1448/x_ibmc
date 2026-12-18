from openpyxl import Workbook, load_workbook

from xibmc import storage_charts


def sample_report():
    return {
        "results": {"errors": 0},
        "as_ssd": {
            "enabled": True,
            "summary": {"seq_read_mib_s": 500, "seq_write_mib_s": 450, "random_read_iops": 1000, "random_write_iops": 900},
            "tests": [
                {"name": "seq-read", "label": "顺序读取", "bandwidth_mib_s": 500, "iops": 500},
                {"name": "seq-write", "label": "顺序写入", "bandwidth_mib_s": 450, "iops": 450},
                {"name": "qd-read-qd1", "label": "随机读 QD1", "iodepth": 1, "bandwidth_mib_s": 1, "iops": 100, "avg_latency_ms": 2, "p99_latency_ms": 3},
                {"name": "qd-read-qd32", "label": "随机读 QD32", "iodepth": 32, "bandwidth_mib_s": 10, "iops": 1000, "avg_latency_ms": 1, "p99_latency_ms": 2},
                {"name": "qd-write-qd1", "label": "随机写 QD1", "iodepth": 1, "bandwidth_mib_s": 0.9, "iops": 90, "avg_latency_ms": 2.2, "p99_latency_ms": 3.2},
                {"name": "qd-write-qd32", "label": "随机写 QD32", "iodepth": 32, "bandwidth_mib_s": 9, "iops": 900, "avg_latency_ms": 1.1, "p99_latency_ms": 2.1},
            ],
        },
    }


def test_storage_chart_data_covers_c01_to_c04():
    data = storage_charts.build_chart_data(sample_report())
    assert [chart["id"] for chart in data["charts"]] == ["C01", "C02", "C03", "C04"]
    assert data["c01"][0]["value"] == 500
    assert data["c02"]["categories"] == ["顺序读", "顺序写"]
    assert data["c03"]["depths"] == [1, 32]
    assert data["c03"]["read_iops"] == [100, 1000]
    assert data["c04"]["write_p99"] == [3.2, 2.1]


def test_storage_chart_html_contains_svg_charts():
    content = storage_charts.render_html(sample_report())
    assert "C01 核心性能总览" in content
    assert "C02 不同场景性能对比" in content
    assert "C03 队列深度-QD 性能曲线" in content
    assert "C04 队列深度-延迟曲线" in content
    assert content.count("<svg") == 6


def test_storage_chart_excel_contains_native_charts():
    workbook = Workbook()
    storage_charts.add_to_excel(workbook, sample_report())
    assert "存储图表" in workbook.sheetnames
    assert len(workbook["存储图表"]._charts) == 5
    assert workbook["图表数据"].sheet_state == "hidden"
