import json
import io
from types import SimpleNamespace

from openpyxl import load_workbook

from xibmc import storage, stress_result_templates


class FakeRun:
    def __init__(self, kinds=None, result=None):
        self.params = SimpleNamespace(password="secret", duration_min=2)
        self.payload = {"result_template_id": "result-storage"}
        self.kinds = kinds or ["disk"]
        self.result = result or {}
        self.logs = ["开始测试", "测试完成"]
        self.metrics = [{"cpu_percent": 80}, {"cpu_percent": 90}]

    def summary(self):
        return {"id": "run-1", "hostname": "node", "host": "192.0.2.1", "kinds": self.kinds, "status": "done", "started_at": 1, "finished_at": 2, "duration_min": 2, "command": "fio", "elapsed_sec": 60}


def test_default_result_templates_and_crud(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "templates.db")
    storage.init_db()
    templates = stress_result_templates.list_templates()
    assert {item["kind"] for item in templates} == {"cpu", "memory", "gpu", "disk"}
    assert all(item.get("fields") for item in templates)
    created = stress_result_templates.save_template({"name": "自定义 CPU", "kind": "cpu", "format": "markdown"})
    assert created["format"] == "markdown"
    assert stress_result_templates.get_template(created["id"])["name"] == "自定义 CPU"
    assert stress_result_templates.delete_template(created["id"]) is True


def test_result_template_supports_multiple_kinds_and_merged_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "multi-kind.db")
    storage.init_db()
    created = stress_result_templates.save_template({
        "name": "CPU 与存储报告",
        "kind": "cpu",
        "kinds": ["cpu", "disk"],
        "format": "html",
        "fields": ["summary", "cpu_model", "read_iops"],
    })
    assert created["kinds"] == ["cpu", "disk"]
    assert created["kind"] == "cpu"
    assert "read_iops" in created["fields"]
    assert stress_result_templates.default_for_kind("disk")["id"] == created["id"]


def test_render_storage_html_and_cpu_json(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "render.db")
    storage.init_db()
    storage_report = {
        "device": {"model": "SSD", "serial": "SN", "filesystem": "ext4", "kernel_version": "6.6", "fio_version": "fio-3.43"},
        "parameters": {"rw": "write", "bs": "1M", "iodepth": 16, "numjobs": 4, "direct_mode": "direct"},
        "results": {"bandwidth_mib_s": 500, "iops": 500, "avg_latency_ms": 1, "p99_latency_ms": 2, "p999_latency_ms": 3, "errors": 0, "cpu_percent": 20, "device_utilization_percent": 80},
        "as_ssd": {"enabled": True, "summary": {"seq_read_mib_s": 500, "random_read_iops": 1000}, "tests": [{"name": "seq-read", "label": "顺序读取", "bandwidth_mib_s": 500, "iops": 500}]},
    }
    run = FakeRun(result={"storage_report": storage_report})
    template = {**stress_result_templates.get_template("result-storage"), "format": "html"}
    media_type, extension, content = stress_result_templates.render_report(run, {"name": "node"}, template)
    assert media_type.startswith("text/html")
    assert extension == "html"
    assert "SSD" in content and "500" in content
    assert "C01 核心性能总览" in content
    assert "C02 不同场景性能对比" in content
    assert "<svg" in content
    assert "执行日志" not in content
    assert "执行结果" not in content

    text_template = {**template, "format": "text"}
    media_type, extension, text = stress_result_templates.render_report(run, {"name": "node"}, text_template)
    assert media_type.startswith("text/plain")
    assert extension == "txt"
    assert "读速度" in text

    cpu_run = FakeRun(kinds=["x86cpu"], result={"kinds": {"x86cpu": {"exit_code": 0}}})
    cpu_run.payload = {"result_template_id": "result-cpu"}
    media_type, extension, content = stress_result_templates.render_report(cpu_run, {"name": "node"}, {**stress_result_templates.get_template("result-cpu"), "format": "json"})
    assert media_type.startswith("application/json")
    data = json.loads(content)
    assert data["run"]["kinds"] == ["x86cpu"]
    assert data["result"] == {}
    assert "logs" not in data
    assert data["selected_fields"]
    assert data["performance_summary"]["cpu"]["avg_cpu_percent"] == 85


def test_render_excel_report(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "excel.db")
    storage.init_db()
    run = FakeRun(result={"storage_report": {"device": {"model": "SSD"}, "parameters": {"as_ssd_test_configs": {"seq-read": {"bs": "1M"}}}, "results": {"read_bandwidth_mib_s": 100}, "as_ssd": {"enabled": True, "tests": [{"label": "顺序读取", "bandwidth_mib_s": 100, "iops": 1000, "avg_latency_ms": 1, "p99_latency_ms": 2, "p999_latency_ms": 3, "total_ios": 1000}]}}})
    media_type, extension, content = stress_result_templates.render_report(run, {"name": "node"}, {**stress_result_templates.get_template("result-storage"), "format": "xlsx"})
    assert media_type.endswith("spreadsheetml.sheet")
    assert extension == "xlsx"
    workbook = load_workbook(io.BytesIO(content))
    assert "存储测试结果模板汇总" in workbook.sheetnames
    assert workbook["存储测试结果模板汇总"]["A2"].value == "顺序读取"
    assert "存储图表" in workbook.sheetnames
    assert len(workbook["存储图表"]._charts) == 2


def test_excel_contains_cpu_performance_summary(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "cpu-excel.db")
    storage.init_db()
    run = FakeRun(kinds=["x86cpu"], result={"kinds": {"x86cpu": {"workers": 8, "iterations": 1000, "errors": 0, "duration_sec": 60}}})
    media_type, extension, content = stress_result_templates.render_report(run, {"name": "node"}, {**stress_result_templates.get_template("result-cpu"), "format": "xlsx"})
    workbook = load_workbook(io.BytesIO(content))
    assert "性能汇总" in workbook.sheetnames
    assert workbook["性能汇总"]["A2"].value == "cpu"


def test_gpu_report_is_exported_with_device_details(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "gpu-export.db")
    storage.init_db()
    gpu_report = {
        "engine": "gpu_burn",
        "devices": [{"index": 0, "status": "OK", "avg_utilization_percent": 98, "max_temperature_c": 65, "avg_memory_used_mb": 1000, "avg_power_w": 220}],
        "results": {"device_count": 1, "failed_devices": [], "errors": 0, "exit_code": 0},
    }
    run = FakeRun(kinds=["gpu"], result={"gpu_report": gpu_report, "kinds": {"gpu": {"exit_code": 0, "gpu_report": gpu_report}}})
    run.payload = {"result_template_id": "result-gpu"}
    template = {**stress_result_templates.get_template("result-gpu"), "format": "html"}
    _, _, content = stress_result_templates.render_report(run, {"name": "node"}, template)
    assert "GPU 压力测试结果" in content
    assert "GPU 0 · OK" in content
    media_type, extension, content = stress_result_templates.render_report(run, {"name": "node"}, {**template, "format": "xlsx"})
    assert media_type.endswith("spreadsheetml.sheet") and extension == "xlsx"
    workbook = load_workbook(io.BytesIO(content))
    assert workbook["GPU压力测试"]["A2"].value == 0


def test_resolve_template_uses_parameter_association(tmp_path, monkeypatch):
    from xibmc import stress_tools

    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "resolve-template.db")
    storage.init_db()
    template = stress_result_templates.save_template({"name": "参数关联模板", "kind": "disk", "format": "html"})
    run = FakeRun(result={})
    run.payload = {"tool": "disk-tool"}
    monkeypatch.setattr(stress_tools, "get_tool", lambda tool_id: {"result_template_id": template["id"]} if tool_id == "disk-tool" else None)
    assert stress_result_templates.resolve_run_template(run, ["disk"])["id"] == template["id"]


def test_multi_kind_run_renders_cpu_and_memory_templates(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "combined-report.db")
    storage.init_db()
    run = FakeRun(kinds=["x86cpu", "memory"], result={"kinds": {"x86cpu": {"exit_code": 0}, "memory": {"exit_code": 0}}})
    run.payload = {}
    templates = stress_result_templates.resolve_run_templates(run, run.kinds)
    assert [item["id"] for item in templates] == ["result-cpu", "result-memory"]
    media_type, extension, content = stress_result_templates.render_run_report(run, {"name": "node"}, run.kinds)
    assert media_type.startswith("text/html") and extension == "html"
    assert "CPU 压力测试报告" in content
    assert "内存压力测试报告" in content
