import json
from types import SimpleNamespace

from xibmc import storage_test


def test_build_fio_command_includes_enterprise_options():
    command = storage_test.build_fio_command("/usr/local/bin/fio", 120, {
        "benchmark_mode": "custom",
        "filename": "/root/fio test.dat",
        "size": "4G",
        "rw": "randrw",
        "rwmixread": 80,
        "bs": "4k",
        "numjobs": 4,
        "iodepth": 32,
        "ioengine": "libaio",
        "direct": True,
        "warmup_sec": 10,
        "verify": True,
        "fsync": True,
        "rate_iops": 1000,
        "rate_mib_s": 500,
        "thinktime_us": 100,
        "nice": 10,
        "cpumask": "0-3",
        "repeat": 2,
        "unlink": True,
    })
    assert "filename='/root/fio test.dat'" in command
    assert "--rwmixread=80" in command
    assert "--ramp_time=10" in command
    assert "--verify=md5" in command
    assert "--fsync=1" in command
    assert "--rate_iops=1000" in command
    assert "--rate=500M" in command
    assert "--thinktime=100" in command
    assert "--cpumask=0-3" in command
    assert "--repeat=2" in command
    assert "--unlink=1" in command
    assert "--output-format=json" in command


def test_parse_storage_report_metrics():
    payload = {
        "fio version": "fio-3.43",
        "jobs": [{
            "error": 0,
            "usr_cpu": 2.5,
            "sys_cpu": 10.5,
            "util": 88.2,
            "read": {
                "bw_bytes": 100 * 1024 * 1024,
                "iops": 1000,
                "total_ios": 10000,
                "lat_ns": {"mean": 2_000_000, "percentile": {"99.000000": 5_000_000, "99.900000": 8_000_000}},
            },
            "write": {
                "bw_bytes": 50 * 1024 * 1024,
                "iops": 500,
                "total_ios": 5000,
                "short_ios": 1,
            },
        }],
    }
    report = storage_test.parse_report(json.dumps(payload), {"rw": "readwrite", "duration_sec": 120}, {
        "device_model": "Test SSD",
        "device_serial": "SN123",
        "filesystem": "ext4",
        "kernel_version": "6.6.0",
        "fio_version": "fio-3.43",
    }, 120)
    assert report["device"]["model"] == "Test SSD"
    assert report["results"]["bandwidth_mib_s"] == 150
    assert report["results"]["read_bandwidth_mib_s"] == 100
    assert report["results"]["write_bandwidth_mib_s"] == 50
    assert report["results"]["read_iops"] == 1000
    assert report["results"]["write_iops"] == 500
    assert report["results"]["read_avg_latency_ms"] == 2
    assert report["results"]["iops"] == 1500
    assert report["results"]["avg_latency_ms"] == 2
    assert report["results"]["p99_latency_ms"] == 5
    assert report["results"]["p999_latency_ms"] == 8
    assert report["results"]["errors"] == 1
    assert report["results"]["cpu_percent"] == 13
    assert report["results"]["device_utilization_percent"] == 88.2
    assert report["parameters"]["duration_sec"] == 120


def test_as_ssd_suite_command_and_summary():
    command = storage_test.build_fio_command("/usr/local/bin/fio", 120, {"benchmark_mode": "as_ssd", "as_ssd_size": "64M"})
    assert "--stonewall" in command
    assert "--ioengine=libaio" in command
    assert "--clat_percentiles=1" in command
    assert "--ramp_time=30" in command
    assert "--name=seq-read" in command
    assert "--name=4k-read" in command
    assert "--name=random-write" in command
    assert "--name=4k-read --rw=randread" in command
    assert command.count("--runtime=600") == 2
    assert command.count("--runtime=300") == 6
    assert command.count("--runtime=900") == 1
    jobs = []
    for name, direction in (("seq-read", "read"), ("seq-write", "write"), ("4k-read", "read"), ("4k-write", "write"), ("random-read", "read"), ("random-write", "write")):
        jobs.append({"jobname": name, direction: {"bw_bytes": 100 * 1024 * 1024, "iops": 1000, "total_ios": 1000, "runtime": 10000, "lat_ns": {"mean": 1000000}, "clat_ns": {"percentile": {"99.000000": 2000000, "99.900000": 3000000}}}})
    report = storage_test.parse_report(json.dumps({"jobs": jobs}), {"benchmark_mode": "as_ssd", "as_ssd_duration_sec": 10}, {}, 60)
    assert report["as_ssd"]["enabled"] is True
    assert len(report["as_ssd"]["tests"]) == 6
    assert report["as_ssd"]["summary"]["seq_read_mib_s"] == 100
    assert report["as_ssd"]["summary"]["access_time_ms"] == 1


def test_as_ssd_selected_tests_and_metrics():
    options = {"benchmark_mode": "as_ssd", "as_ssd_tests": ["seq-read", "random-write"], "result_metrics": ["iops"]}
    command = storage_test.build_fio_command("/usr/local/bin/fio", 60, options)
    assert "--name=seq-read" in command
    assert "--name=random-write" in command
    assert "--name=seq-write" not in command
    assert "--name=4k-read" not in command
    normalized = storage_test.normalize_options(options)
    assert normalized["result_metrics"] == ["iops"]


def test_as_ssd_custom_test_parameters():
    options = {"benchmark_mode": "as_ssd", "as_ssd_tests": ["random-read"], "as_ssd_test_configs": {"random-read": {"label": "自定义随机读", "bs": "8k", "numjobs": 32, "iodepth": 32, "duration_sec": 45}}}
    command = storage_test.build_fio_command("/usr/local/bin/fio", 300, options)
    assert "--name=random-read" in command
    assert "--bs=8k" in command
    assert "--numjobs=32" in command
    assert "--iodepth=32" in command
    assert "--runtime=300" in command


def test_as_ssd_total_duration_is_shared_by_selected_tests():
    command = storage_test.build_fio_command("/usr/local/bin/fio", 60, {"benchmark_mode": "as_ssd", "as_ssd_tests": ["seq-read", "random-write"]})
    assert command.count("--runtime=600") == 1
    assert command.count("--runtime=300") == 1


def test_storage_default_file_size_is_eight_gib():
    assert storage_test.normalize_options({})["as_ssd_size"] == "8G"


def test_as_ssd_total_file_size_is_shared_across_jobs():
    command = storage_test.build_fio_command("/usr/local/bin/fio", 60, {"benchmark_mode": "as_ssd", "as_ssd_tests": ["seq-read", "random-read"]})
    assert "--name=seq-read --rw=read --bs=1M --size=8G" in command
    assert "--name=random-read --rw=randread --bs=4k --size=2G" in command
    assert "--filename=/root/xibmc-fio-disk.dat.seq-read" in command
    assert "--filename=/root/xibmc-fio-disk.dat.random-read" in command
    assert "find /root -maxdepth 1" in command
    assert "-name 'xibmc-fio-disk.dat.*'" in command
    assert "seq-read.*" not in command
    assert "status=$?" in command
    assert command.endswith("(exit $status)")


def test_custom_fio_command_preserves_exit_status_for_caller():
    command = storage_test.build_fio_command("/usr/local/bin/fio", 60, {"benchmark_mode": "custom"})
    assert "exit $status" in command
    assert command.endswith("(exit $status)")
    assert "find /root -maxdepth 1 -type f -name 'xibmc-fio-disk.dat.*'" in command


def test_enterprise_suite_expands_mixed_scans_and_sustained_write():
    options = {
        "benchmark_mode": "as_ssd",
        "as_ssd_tests": ["mixed-70", "qd-read", "jobs-write", "sustained-write", "stability"],
        "iodepth_scan_values": [1, 32, 128],
        "numjobs_scan_values": [1, 4, 8],
    }
    normalized = storage_test.normalize_options(options)
    command = storage_test.build_fio_command("/usr/local/bin/fio", 60, options)
    assert "--name=mixed-70 --rw=randrw" in command
    assert "--rwmixread=70" in command
    assert "--name=qd-read-qd1" in command
    assert "--name=qd-read-qd128" in command
    assert "--name=jobs-write-jobs8" in command
    assert "--name=sustained-write --rw=write" in command
    assert "--name=stability --rw=randrw" in command
    assert storage_test.suite_job_count(options) == 9
    assert storage_test.suite_duration_sec(60, options) == 110 * 60
    assert normalized["result_metrics"] == list(storage_test._RESULT_METRICS)


def test_enterprise_suite_report_includes_stability_and_reliability_metrics():
    payload = {"jobs": [{
        "jobname": "sustained-write",
        "error": 1,
        "usr_cpu": 12,
        "sys_cpu": 8,
        "util": 99.5,
        "bw_min": 100 * 1024,
        "bw_max": 300 * 1024,
        "iops_min": 100,
        "iops_max": 300,
        "write": {
            "bw_bytes": 200 * 1024 * 1024,
            "iops": 200,
            "total_ios": 1000,
            "lat_ns": {"mean": 1_000_000},
            "clat_ns": {"percentile": {"99.000000": 2_000_000, "99.900000": 3_000_000}},
        },
    }]}
    report = storage_test.parse_report(json.dumps(payload), {"benchmark_mode": "as_ssd", "as_ssd_tests": ["sustained-write"]}, {}, 900)
    test = report["as_ssd"]["tests"][0]
    assert test["sustained_bw_mib_s"] == 100
    assert test["bw_stability_percent"] == 100
    assert test["iops_stability_percent"] == 100
    assert test["errors"] == 1
    assert test["cpu_percent"] == 20
    assert test["device_utilization_percent"] == 99.5
    assert report["as_ssd"]["summary"]["sustained_write_min_mib_s"] == 100


def test_as_ssd_report_parameters_do_not_duplicate_per_test_options():
    report = storage_test.parse_report(json.dumps({"jobs": []}), {"benchmark_mode": "as_ssd", "as_ssd_tests": ["seq-read"]}, {}, 600)
    params = report["parameters"]
    assert "rw" not in params
    assert "bs" not in params
    assert "numjobs" not in params
    assert "iodepth" not in params
    assert params["as_ssd_test_configs"]["seq-read"]["bs"] == "1M"
    assert params["as_ssd_size"] == "8G"


def test_random_write_uses_write_direction_and_sequential_iops_note():
    payload = {"jobs": [{
        "jobname": "random-write",
        "write": {"bw_bytes": 4006830, "iops": 978.230073, "total_ios": 293470},
    }]}
    report = storage_test.parse_report(json.dumps(payload), {"benchmark_mode": "as_ssd", "as_ssd_tests": ["random-write"]}, {}, 300)
    test = report["as_ssd"]["tests"][0]
    assert test["iops"] == 978.23
    assert test["bandwidth_mib_s"] == 3.82

    payload = {"jobs": [{
        "jobname": "seq-read",
        "read": {"bw_bytes": 391393765, "iops": 373.262182, "total_ios": 111985},
    }]}
    report = storage_test.parse_report(json.dumps(payload), {"benchmark_mode": "as_ssd", "as_ssd_tests": ["seq-read"]}, {}, 300)
    test = report["as_ssd"]["tests"][0]
    assert test["iops_bw_equivalent"] is True
    assert "正常换算" in test["metrics_note"]


def test_combined_bandwidth_iops_workload_command_and_report():
    options = {"benchmark_mode": "as_ssd", "as_ssd_tests": ["combined"]}
    command = storage_test.build_fio_command("/usr/local/bin/fio", 300, options)
    assert "--name=combined --rw=randrw" in command
    assert "--bssplit=4k/70:1M/30" in command
    assert "--rwmixread=70" in command
    payload = {"jobs": [{
        "jobname": "combined",
        "read": {"bw_bytes": 70 * 1024 * 1024, "iops": 7000, "total_ios": 1000, "lat_ns": {"mean": 1_000_000}},
        "write": {"bw_bytes": 30 * 1024 * 1024, "iops": 3000, "total_ios": 500, "lat_ns": {"mean": 2_000_000}},
    }]}
    report = storage_test.parse_report(json.dumps(payload), options, {}, 300)
    test = report["as_ssd"]["tests"][0]
    assert test["bandwidth_mib_s"] == 100
    assert test["iops"] == 10000
    assert test["bssplit"] == "4k/70:1M/30"
    assert report["as_ssd"]["summary"]["combined_bandwidth_mib_s"] == 100
    assert report["as_ssd"]["summary"]["combined_iops"] == 10000


def test_fio_ioengine_falls_back_to_sync_when_libaio_is_missing():
    class FakeTransport:
        def __init__(self, exit_code=1, output=""):
            self.exit_code = exit_code
            self.output = output

        def run(self, command, timeout=0):
            return SimpleNamespace(exit_code=self.exit_code, stdout=self.output, stderr="")

    options = {"ioengine": "libaio"}
    messages = []
    engine = storage_test.ensure_ioengine(FakeTransport(output="fio: engine libaio not loadable\nfio: failed to load engine"), "/usr/local/bin/fio", options, messages.append)
    assert engine == "sync"
    assert options["ioengine"] == "sync"
    assert messages == ["libaio/io_uring 均不可用，已回退为 sync；队列深度和并发扫描结果仅作参考"]

    options = {"ioengine": "libaio"}
    assert storage_test.ensure_ioengine(FakeTransport(exit_code=0, output='{"jobs": []}'), "/usr/local/bin/fio", options) == "libaio"
