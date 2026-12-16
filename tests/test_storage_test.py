import json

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
    assert "--name=seq-read" in command
    assert "--name=4k-read" in command
    assert "--name=random-write" in command
    assert command.count("--runtime=20") == 6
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
    command = storage_test.build_fio_command("/usr/local/bin/fio", 90, options)
    assert "--name=random-read" in command
    assert "--bs=8k" in command
    assert "--numjobs=32" in command
    assert "--iodepth=32" in command
    assert "--runtime=90" in command


def test_as_ssd_total_duration_is_shared_by_selected_tests():
    command = storage_test.build_fio_command("/usr/local/bin/fio", 60, {"benchmark_mode": "as_ssd", "as_ssd_tests": ["seq-read", "random-write"]})
    assert command.count("--runtime=30") == 2
