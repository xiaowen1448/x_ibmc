"""存储测试参数、fio 命令与企业级结果报告。"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from typing import Any

_DEFAULTS: dict[str, Any] = {
    "filename": "/root/xibmc-fio-disk.dat",
    "size": "8G",
    "rw": "write",
    "rwmixread": 70,
    "bs": "1M",
    "numjobs": 1,
    "iodepth": 1,
    "ioengine": "libaio",
    "direct": True,
    "warmup_sec": 30,
    "verify": False,
    "verify_fatal": True,
    "continue_on_error": False,
    "fsync": False,
    "end_fsync": False,
    "rate_iops": 0,
    "log_avg_msec": 1000,
    "time_based": True,
    "group_reporting": True,
    "rate_mib_s": 0,
    "thinktime_us": 0,
    "nice": 0,
    "cpumask": "",
    "numa_membind": "",
    "clat_percentiles": False,
    "repeat": 1,
    "unlink": False,
    "overwrite": False,
    "sparse": False,
    "fallocate": False,
    "write_barrier": False,
    "iodepth_batch": 0,
    "iodepth_batch_complete": 0,
    "randseed": 0,
    "offset": "",
    "area_unit": "",
    "benchmark_mode": "as_ssd",
    "as_ssd_duration_sec": 600,
    "as_ssd_size": "8G",
    "as_ssd_tests": ["seq-read", "seq-write", "4k-read", "4k-write", "random-read", "random-write", "mixed-70", "combined", "sustained-write"],
    "iodepth_scan_values": [1, 32, 128],
    "numjobs_scan_values": [1, 4, 8],
    "as_ssd_test_configs": {
        "seq-read": {"label": "顺序读取", "bs": "1M", "numjobs": 1, "iodepth": 32, "duration_sec": 600},
        "seq-write": {"label": "顺序写入", "bs": "1M", "numjobs": 1, "iodepth": 32, "duration_sec": 600},
        "4k-read": {"label": "4K 随机读取 QD1", "bs": "4k", "numjobs": 1, "iodepth": 1, "duration_sec": 300},
        "4k-write": {"label": "4K 随机写入 QD1", "bs": "4k", "numjobs": 1, "iodepth": 1, "duration_sec": 300},
        "random-read": {"label": "4K 随机读取高队列", "bs": "4k", "numjobs": 4, "iodepth": 32, "duration_sec": 300},
        "random-write": {"label": "4K 随机写入高队列", "bs": "4k", "numjobs": 4, "iodepth": 32, "duration_sec": 300},
        "mixed-70": {"label": "4K 混合随机读写 70/30", "bs": "4k", "numjobs": 4, "iodepth": 32, "rwmixread": 70, "duration_sec": 300},
        "mixed-50": {"label": "4K 混合随机读写 50/50", "bs": "4k", "numjobs": 4, "iodepth": 32, "rwmixread": 50, "duration_sec": 300},
        "mixed-30": {"label": "4K 混合随机读写 30/70", "bs": "4k", "numjobs": 4, "iodepth": 32, "rwmixread": 30, "duration_sec": 300},
        "combined": {"label": "BW+IOPS 混合负载", "bs": "4k", "bssplit": "4k/70:1M/30", "numjobs": 4, "iodepth": 32, "rwmixread": 70, "duration_sec": 300},
        "qd-read": {"label": "4K 随机读队列深度扫描", "bs": "4k", "numjobs": 1, "iodepth": 32, "duration_sec": 300},
        "qd-write": {"label": "4K 随机写队列深度扫描", "bs": "4k", "numjobs": 1, "iodepth": 32, "duration_sec": 300},
        "jobs-read": {"label": "4K 随机读并发数扫描", "bs": "4k", "numjobs": 4, "iodepth": 32, "duration_sec": 300},
        "jobs-write": {"label": "4K 随机写并发数扫描", "bs": "4k", "numjobs": 4, "iodepth": 32, "duration_sec": 300},
        "sustained-write": {"label": "持续写入（SLC Cache 耗尽后）", "bs": "1M", "numjobs": 1, "iodepth": 32, "duration_sec": 900},
        "stability": {"label": "长时间混合负载稳定性", "bs": "4k", "numjobs": 4, "iodepth": 32, "rwmixread": 70, "duration_sec": 3600},
    },
    "result_metrics": ["bandwidth", "iops", "access_time", "p99_latency", "p999_latency", "errors", "cpu_utilization", "device_utilization", "stability"],
}

_MIN_SUITE_TEST_SEC = 300
_RESULT_METRICS = ("bandwidth", "iops", "access_time", "p99_latency", "p999_latency", "errors", "cpu_utilization", "device_utilization", "stability")
_CUSTOM_ONLY_OPTIONS = {
    "size", "rw", "rwmixread", "bs", "numjobs", "iodepth", "verify", "verify_fatal",
    "continue_on_error", "fsync", "end_fsync", "rate_iops", "rate_mib_s", "thinktime_us",
    "nice", "cpumask", "numa_membind", "repeat", "unlink", "overwrite", "sparse",
    "fallocate", "write_barrier", "iodepth_batch", "iodepth_batch_complete", "randseed",
    "offset", "area_unit", "log_avg_msec", "time_based", "group_reporting", "clat_percentiles",
}


def normalize_options(options: dict[str, Any] | None) -> dict[str, Any]:
    result = dict(_DEFAULTS)
    for key, value in (options or {}).items():
        if key in result:
            result[key] = value
    for key in ("numjobs", "iodepth", "warmup_sec", "rate_iops", "log_avg_msec", "rate_mib_s", "thinktime_us", "nice", "repeat", "iodepth_batch", "iodepth_batch_complete", "randseed", "as_ssd_duration_sec"):
        result[key] = max(0, int(result.get(key) or 0))
    result["numjobs"] = max(1, result["numjobs"])
    result["iodepth"] = max(1, result["iodepth"])
    result["rwmixread"] = max(0, min(100, int(result.get("rwmixread") or 0)))
    result["filename"] = str(result.get("filename") or _DEFAULTS["filename"])
    result["size"] = str(result.get("size") or _DEFAULTS["size"])
    result["bs"] = str(result.get("bs") or _DEFAULTS["bs"])
    result["rw"] = str(result.get("rw") or _DEFAULTS["rw"])
    result["ioengine"] = str(result.get("ioengine") or _DEFAULTS["ioengine"])
    for key in ("cpumask", "numa_membind", "offset", "area_unit"):
        result[key] = str(result.get(key) or "")
    result["repeat"] = max(1, result["repeat"])
    result["benchmark_mode"] = str(result.get("benchmark_mode") or "custom")
    result["as_ssd_duration_sec"] = max(_MIN_SUITE_TEST_SEC, int(result.get("as_ssd_duration_sec") or 600))
    result["as_ssd_size"] = str(result.get("as_ssd_size") or "8G")
    for key, fallback in (("iodepth_scan_values", _DEFAULTS["iodepth_scan_values"]), ("numjobs_scan_values", _DEFAULTS["numjobs_scan_values"])):
        values = result.get(key) or fallback
        result[key] = sorted({max(1, int(value)) for value in values if int(value) > 0}) or list(fallback)
    valid_tests = set(_DEFAULTS["as_ssd_test_configs"])
    tests = result.get("as_ssd_tests") or list(_DEFAULTS["as_ssd_test_configs"])
    aliases = {"4k64-read": "random-read", "4k64-write": "random-write", "4k1-read": "4k-read", "4k1-write": "4k-write"}
    tests = [aliases.get(item, item) for item in tests]
    result["as_ssd_tests"] = [item for item in dict.fromkeys(tests) if item in valid_tests]
    configs = {key: dict(value) for key, value in _DEFAULTS["as_ssd_test_configs"].items()}
    for key, value in (result.get("as_ssd_test_configs") or {}).items():
        if key in configs and isinstance(value, dict):
            configs[key].update(value)
    for key, value in configs.items():
        value["label"] = str(value.get("label") or key)
        value["bs"] = str(value.get("bs") or "4k")
        value["numjobs"] = max(1, int(value.get("numjobs") or 1))
        value["iodepth"] = max(1, int(value.get("iodepth") or 1))
        value["rwmixread"] = max(0, min(100, int(value.get("rwmixread") or 70)))
        value["bssplit"] = str(value.get("bssplit") or "")
        value["duration_sec"] = max(_MIN_SUITE_TEST_SEC, int(value.get("duration_sec") or result["as_ssd_duration_sec"]))
    result["as_ssd_test_configs"] = configs
    metrics = result.get("result_metrics") or list(_RESULT_METRICS)
    result["result_metrics"] = [item for item in _RESULT_METRICS if item in metrics]
    return result


def _size_bytes(value: str) -> int:
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([KMGTP]?)(?:i?B)?\s*", str(value), re.IGNORECASE)
    if not match:
        return 1024 ** 3
    power = "KMGTP".find(match.group(2).upper()) + 1 if match.group(2) else 0
    return int(float(match.group(1)) * 1024 ** power)


def _format_size(size: int) -> str:
    for unit in ("T", "G", "M", "K"):
        if size >= 1024 ** ("KMGTP".index(unit) + 1):
            return f"{size / 1024 ** ('KMGTP'.index(unit) + 1):g}{unit}"
    return f"{size}B"


def cleanup_fio_files(filename: str) -> str:
    if not filename or filename.startswith("/dev/"):
        return ""
    directory = os.path.dirname(filename) or "."
    pattern = shlex.quote(os.path.basename(filename) + ".*")
    return f"find {shlex.quote(directory)} -maxdepth 1 -type f -name {pattern} -delete 2>/dev/null; rm -f -- {shlex.quote(filename)} 2>/dev/null; "


def ensure_ioengine(transport: Any | None, binary: str, options: dict[str, Any], on_fallback: Any = None) -> str:
    engine = str(options.get("ioengine") or "sync")
    if engine not in {"libaio", "io_uring"}:
        return engine

    def probe(candidate: str) -> bool:
        command = (
            f"probe_file=$(mktemp /tmp/xibmc-fio-probe.XXXXXX); "
            f"{shlex.quote(binary)} --name=ioengine-probe --filename=$probe_file --size=4k --rw=read --bs=4k "
            f"--ioengine={shlex.quote(candidate)} --direct=1 --runtime=1 --output-format=json; "
            "status=$?; rm -f -- $probe_file; exit $status"
        )
        if transport is None:
            result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=15)
            return result.returncode == 0
        result = transport.run(command, timeout=15)
        return result.exit_code == 0 and '"jobs"' in (result.stdout or "")

    candidates = list(dict.fromkeys([engine, "io_uring", "libaio"]))
    for candidate in candidates:
        if probe(candidate):
            if candidate != engine and callable(on_fallback):
                on_fallback(f"IO 引擎 {engine} 不可用，已切换为 {candidate}")
            options["ioengine"] = candidate
            return candidate

    install_command = (
        "if command -v apt-get >/dev/null 2>&1; then apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y libaio1; "
        "elif command -v dnf >/dev/null 2>&1; then dnf install -y libaio libaio-devel; "
        "elif command -v yum >/dev/null 2>&1; then yum install -y libaio libaio-devel; "
        "elif command -v zypper >/dev/null 2>&1; then zypper --non-interactive install -y libaio; else exit 1; fi"
    )
    try:
        if transport is None:
            subprocess.run(install_command, shell=True, capture_output=True, text=True, timeout=300)
        else:
            transport.run_privileged(install_command, timeout=300)
    except Exception:
        pass
    for candidate in ("libaio", "io_uring"):
        if probe(candidate):
            options["ioengine"] = candidate
            if callable(on_fallback):
                on_fallback(f"已安装 IO 引擎依赖并切换为 {candidate}")
            return candidate

    options["ioengine"] = "sync"
    if callable(on_fallback):
        on_fallback("libaio/io_uring 均不可用，已回退为 sync；队列深度和并发扫描结果仅作参考")
    return "sync"


def _suite_rw(name: str) -> str:
    if name.startswith("seq-"):
        return "write" if name.endswith("write") else "read"
    if name.startswith("mixed-") or name in {"stability", "combined"}:
        return "randrw"
    if name.startswith("sustained-"):
        return "write"
    return "randwrite" if name.endswith("write") else "randread"


def _suite_job_specs(options: dict[str, Any]) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for name in options["as_ssd_tests"]:
        config = options["as_ssd_test_configs"][name]
        common = {
            "group": name,
            "label": config["label"],
            "rw": _suite_rw(name),
            "bs": config["bs"],
            "numjobs": config["numjobs"],
            "iodepth": config["iodepth"],
            "rwmixread": config.get("rwmixread") if name.startswith("mixed-") or name in {"stability", "combined"} else None,
            "bssplit": config.get("bssplit") or "",
            "category": "stability" if name == "stability" else "sustained" if name == "sustained-write" else "standard",
        }
        if name in {"qd-read", "qd-write"}:
            for depth in options["iodepth_scan_values"]:
                specs.append({**common, "name": f"{name}-qd{depth}", "label": f"{config['label']} · QD={depth}", "iodepth": depth})
        elif name in {"jobs-read", "jobs-write"}:
            for jobs in options["numjobs_scan_values"]:
                specs.append({**common, "name": f"{name}-jobs{jobs}", "label": f"{config['label']} · jobs={jobs}", "numjobs": jobs})
        else:
            specs.append({**common, "name": name})
    return specs


def _suite_schedule(options: dict[str, Any], duration_sec: int) -> list[tuple[dict[str, Any], int]]:
    specs = _suite_job_specs(options)
    if not specs:
        return []
    minimums = [max(_MIN_SUITE_TEST_SEC, int(options["as_ssd_test_configs"][spec["group"]]["duration_sec"])) for spec in specs]
    minimum_total = sum(minimums)
    target = max(minimum_total, int(duration_sec))
    if target == minimum_total:
        return list(zip(specs, minimums))
    extra = target - minimum_total
    runtimes = [minimum + extra * minimum // minimum_total for minimum in minimums]
    for index in range(target - sum(runtimes)):
        runtimes[index] += 1
    return list(zip(specs, runtimes))


def suite_duration_sec(duration_sec: int, options: dict[str, Any] | None) -> int:
    normalized = normalize_options(options)
    if normalized["benchmark_mode"] != "as_ssd":
        return max(1, int(duration_sec))
    return sum(runtime for _, runtime in _suite_schedule(normalized, duration_sec))


def suite_job_count(options: dict[str, Any] | None) -> int:
    normalized = normalize_options(options)
    return len(_suite_job_specs(normalized)) if normalized["benchmark_mode"] == "as_ssd" else 1


def _report_parameters(options: dict[str, Any], duration_sec: int) -> dict[str, Any]:
    parameters = dict(options)
    if options["benchmark_mode"] == "as_ssd":
        for key in _CUSTOM_ONLY_OPTIONS:
            parameters.pop(key, None)
    parameters.update({
        "duration_sec": int(duration_sec),
        "test_file": options["filename"],
        "direct_mode": "direct" if options["direct"] else "buffered",
    })
    return parameters


def build_fio_command(binary: str, duration_sec: int, options: dict[str, Any] | None) -> str:
    options = normalize_options(options)
    if options["benchmark_mode"] == "as_ssd":
        parts = [
            shlex.quote(binary),
            "--output-format=json",
            "--stonewall",
            "--time_based",
            "--group_reporting",
            f"--ioengine={shlex.quote(options['ioengine'])}",
            "--clat_percentiles=1",
        ]
        if options["warmup_sec"]:
            parts.append(f"--ramp_time={options['warmup_sec']}")
        for spec, runtime in _suite_schedule(options, duration_sec):
            name = spec["name"]
            block_size = max(4096, _size_bytes(spec["bs"]))
            job_size = _size_bytes(options["as_ssd_size"]) // max(1, int(spec["numjobs"]))
            job_size = max(block_size, job_size)
            job_filename = f"{options['filename']}.{name}"
            parts += [
                f"--name={name}",
                f"--rw={spec['rw']}",
                f"--bs={shlex.quote(spec['bs'])}",
                f"--size={_format_size(job_size)}",
                f"--numjobs={spec['numjobs']}",
                f"--iodepth={spec['iodepth']}",
                f"--runtime={runtime}",
                f"--filename={shlex.quote(job_filename)}",
                f"--direct={1 if options['direct'] else 0}",
                "--unlink=1",
            ]
            if spec["rwmixread"] is not None:
                parts.append(f"--rwmixread={spec['rwmixread']}")
            if spec["bssplit"]:
                parts.append(f"--bssplit={shlex.quote(spec['bssplit'])}")
        cleanup = cleanup_fio_files(options["filename"])
        return f"{cleanup}{' '.join(parts)}; status=$?; {cleanup}(exit $status)"
    parts = [
        shlex.quote(binary),
        "--name=stress",
        f"--filename={shlex.quote(options['filename'])}",
        f"--size={shlex.quote(options['size'])}",
        f"--rw={shlex.quote(options['rw'])}",
        f"--bs={shlex.quote(options['bs'])}",
        f"--numjobs={options['numjobs']}",
        f"--iodepth={options['iodepth']}",
        f"--ioengine={shlex.quote(options['ioengine'])}",
        f"--direct={1 if options['direct'] else 0}",
        f"--runtime={int(duration_sec)}",
        "--output-format=json",
    ]
    if options["time_based"]:
        parts.append("--time_based")
    if options["warmup_sec"]:
        parts.append(f"--ramp_time={options['warmup_sec']}")
    if options["rw"] in {"readwrite", "randrw", "trimwrite"}:
        parts.append(f"--rwmixread={options['rwmixread']}")
    if options["rate_iops"]:
        parts.append(f"--rate_iops={options['rate_iops']}")
    if options["log_avg_msec"]:
        parts.append(f"--log_avg_msec={options['log_avg_msec']}")
    if options["verify"]:
        parts.append("--verify=md5")
    if options["verify_fatal"]:
        parts.append("--verify_fatal=1")
    if options["continue_on_error"]:
        parts.append("--continue_on_error=1")
    if options["fsync"]:
        parts.append("--fsync=1")
    if options["end_fsync"]:
        parts.append("--end_fsync=1")
    if options["group_reporting"]:
        parts.append("--group_reporting")
    if options["rate_mib_s"]:
        parts.append(f"--rate={options['rate_mib_s']}M")
    if options["thinktime_us"]:
        parts.append(f"--thinktime={options['thinktime_us']}")
    if options["nice"]:
        parts.append(f"--nice={options['nice']}")
    if options["cpumask"]:
        parts.append(f"--cpumask={shlex.quote(options['cpumask'])}")
    if options["numa_membind"]:
        parts.append(f"--numa_membind={shlex.quote(options['numa_membind'])}")
    if options["clat_percentiles"]:
        parts.append("--clat_percentiles=1")
    if options["repeat"] > 1:
        parts.append(f"--repeat={options['repeat']}")
    if options["unlink"]:
        parts.append("--unlink=1")
    if options["overwrite"]:
        parts.append("--overwrite=1")
    if options["sparse"]:
        parts.append("--sparse=1")
    if options["fallocate"]:
        parts.append("--fallocate=1")
    if options["write_barrier"]:
        parts.append("--write_barrier=1")
    if options["iodepth_batch"]:
        parts.append(f"--iodepth_batch={options['iodepth_batch']}")
    if options["iodepth_batch_complete"]:
        parts.append(f"--iodepth_batch_complete={options['iodepth_batch_complete']}")
    if options["randseed"]:
        parts.append(f"--randseed={options['randseed']}")
    if options["offset"]:
        parts.append(f"--offset={shlex.quote(options['offset'])}")
    if options["area_unit"]:
        parts.append(f"--area_unit={shlex.quote(options['area_unit'])}")
    cleanup = cleanup_fio_files(options["filename"])
    return f"{cleanup}{' '.join(parts)}; status=$?; {cleanup}(exit $status)"


def _run(transport: Any, command: str, timeout: int = 30) -> str:
    runner = getattr(transport, "run_privileged", None)
    result = runner(command, timeout=timeout) if callable(runner) else transport.run(command, timeout=timeout)
    return ((result.stdout or "") + (result.stderr or "")).strip()


def collect_metadata(transport: Any | None = None, binary: str = "fio") -> dict[str, Any]:
    filename = ""
    try:
        if transport is not None:
            kernel = _run(transport, "uname -r")
            version = _run(transport, f"{shlex.quote(binary)} --version")
        else:
            kernel = subprocess.check_output(["uname", "-r"], text=True, timeout=5).strip()
            version = subprocess.check_output([binary, "--version"], text=True, timeout=5).strip()
    except Exception:
        kernel = kernel if "kernel" in locals() else ""
        version = version if "version" in locals() else ""
    return {"kernel_version": kernel, "fio_version": version}


def collect_device_metadata(transport: Any, filename: str, binary: str = "fio") -> dict[str, Any]:
    metadata = collect_metadata(transport, binary)
    quoted = shlex.quote(filename)
    raw = filename.startswith("/dev/")
    target = filename if raw else os.path.dirname(filename) or "/"
    quoted_target = shlex.quote(target)
    source = _run(transport, f"findmnt -n -o SOURCE -T {quoted_target} 2>/dev/null || true")
    filesystem = _run(transport, f"findmnt -n -o FSTYPE -T {quoted_target} 2>/dev/null || stat -f -c %T {quoted_target} 2>/dev/null || true")
    mountpoint = _run(transport, f"findmnt -n -o TARGET -T {quoted_target} 2>/dev/null || true")
    model = serial = ""
    if source:
        info = _run(transport, f"lsblk -s -n -P -o MODEL,SERIAL {shlex.quote(source)} 2>/dev/null || true")
        models = [value.strip() for value in re.findall(r'MODEL="([^"]*)"', info) if value.strip()]
        serials = [value.strip() for value in re.findall(r'SERIAL="([^"]*)"', info) if value.strip()]
        model = models[0] if models else ""
        serial = serials[0] if serials else ""
    metadata.update({
        "device_model": model,
        "device_serial": serial,
        "source_device": source,
        "filesystem": filesystem or ("裸设备" if raw else "文件"),
        "mountpoint": mountpoint,
        "raw_device": raw,
    })
    return metadata


def _percentile(values: dict[str, Any], percentile: float) -> float:
    if not isinstance(values, dict):
        return 0
    target = f"{percentile:.6f}"
    for key, value in values.items():
        if key == target:
            return float(value)
    numeric = sorted((float(key), float(value)) for key, value in values.items() if str(key).replace(".", "", 1).isdigit())
    if not numeric:
        return 0
    return min(numeric, key=lambda item: abs(item[0] - percentile))[1]


def _merge_io(stats: dict[str, Any]) -> dict[str, float]:
    result = {"bytes": 0.0, "iops": 0.0, "ios": 0.0, "errors": 0.0, "read_bytes": 0.0, "write_bytes": 0.0, "trim_bytes": 0.0, "read_iops": 0.0, "write_iops": 0.0, "trim_iops": 0.0}
    latencies: list[dict[str, Any]] = []
    for key in ("read", "write", "trim"):
        item = stats.get(key) or {}
        result["bytes"] += float(item.get("bw_bytes") or 0)
        result["iops"] += float(item.get("iops") or 0)
        result["ios"] += float(item.get("total_ios") or 0)
        result["errors"] += float(item.get("short_ios") or 0) + float(item.get("dropped_ios") or 0)
        result[f"{key}_bytes"] += float(item.get("bw_bytes") or 0)
        result[f"{key}_iops"] += float(item.get("iops") or 0)
        if float(item.get("total_ios") or 0) > 0 and (item.get("lat_ns") or item.get("clat_ns")):
            latencies.append(item)
    if latencies:
        lat = latencies[0].get("lat_ns") or {}
        clat = latencies[0].get("clat_ns") or {}
        percentiles = clat.get("percentile") or lat.get("percentile") or {}
        result["avg_latency_ms"] = float(lat.get("mean") or clat.get("mean") or 0) / 1_000_000
        result["p99_latency_ms"] = _percentile(percentiles, 99) / 1_000_000
        result["p999_latency_ms"] = _percentile(percentiles, 99.9) / 1_000_000
    else:
        result.update({"avg_latency_ms": 0, "p99_latency_ms": 0, "p999_latency_ms": 0})
    return result


def _direction_metrics(stats: dict[str, Any]) -> dict[str, float]:
    lat = stats.get("lat_ns") or {}
    clat = stats.get("clat_ns") or {}
    percentiles = clat.get("percentile") or lat.get("percentile") or {}
    return {
        "bytes": float(stats.get("bw_bytes") or 0),
        "iops": float(stats.get("iops") or 0),
        "ios": float(stats.get("total_ios") or 0),
        "avg_latency_ms": float(lat.get("mean") or clat.get("mean") or 0) / 1_000_000,
        "p99_latency_ms": _percentile(percentiles, 99) / 1_000_000,
        "p999_latency_ms": _percentile(percentiles, 99.9) / 1_000_000,
    }


def _mixed_metrics(stats: dict[str, Any]) -> dict[str, float]:
    directions = [_direction_metrics(stats.get(key) or {}) for key in ("read", "write")]
    total_ios = sum(item["ios"] for item in directions)
    return {
        "bytes": sum(item["bytes"] for item in directions),
        "iops": sum(item["iops"] for item in directions),
        "ios": total_ios,
        "avg_latency_ms": sum(item["avg_latency_ms"] * item["ios"] for item in directions) / total_ios if total_ios else 0,
        "p99_latency_ms": max((item["p99_latency_ms"] for item in directions), default=0),
        "p999_latency_ms": max((item["p999_latency_ms"] for item in directions), default=0),
    }


def parse_report(output: str, options: dict[str, Any], metadata: dict[str, Any] | None = None, duration_sec: int = 0) -> dict[str, Any]:
    options = normalize_options(options)
    metadata = metadata or {}
    payload: dict[str, Any] = {}
    text = output.strip()
    if text:
        try:
            payload = json.loads(text[text.find("{"):])
        except (ValueError, TypeError):
            payload = {}
    jobs = payload.get("jobs") or []
    merged = _merge_io(jobs[0]) if jobs else {"bytes": 0, "iops": 0, "ios": 0, "errors": 0, "avg_latency_ms": 0, "p99_latency_ms": 0, "p999_latency_ms": 0, "read_bytes": 0, "write_bytes": 0, "trim_bytes": 0, "read_iops": 0, "write_iops": 0, "trim_iops": 0}
    error_count = int(sum(float(job.get("error") or 0) + _merge_io(job)["errors"] for job in jobs))
    cpu = max((float(job.get("usr_cpu") or 0) + float(job.get("sys_cpu") or 0) for job in jobs), default=0)
    utilization_values = [float(job["util"]) for job in jobs if job.get("util") is not None]
    utilization = max(utilization_values) if utilization_values else None
    directions = {key: _direction_metrics(jobs[0].get(key) or {}) if jobs else _direction_metrics({}) for key in ("read", "write", "trim")}
    bw_values = [float(value) for job in jobs for key in ("bw_min", "bw_max") if (value := job.get(key)) is not None]
    iops_values = [float(value) for job in jobs for key in ("iops_min", "iops_max") if (value := job.get(key)) is not None]
    as_ssd_jobs = []
    as_ssd_summary = {}
    if options["benchmark_mode"] == "as_ssd":
        specs = {spec["name"]: spec for spec in _suite_job_specs(options)}
        grouped: dict[str, list[dict[str, Any]]] = {}
        for job in jobs:
            name = str(job.get("jobname") or "")
            if name in specs:
                grouped.setdefault(name, []).append(job)
        for name, group in grouped.items():
            spec = specs[name]
            if spec["rw"] == "randrw":
                metrics_list = [_mixed_metrics(job) for job in group]
            else:
                direction = "write" if spec["rw"] in {"write", "randwrite", "trimwrite"} else "read"
                metrics_list = [_direction_metrics(job.get(direction) or {}) for job in group]
            total_ios = sum(item["ios"] for item in metrics_list)
            metrics = {
                "bytes": sum(item["bytes"] for item in metrics_list),
                "iops": sum(item["iops"] for item in metrics_list),
                "ios": total_ios,
                "avg_latency_ms": sum(item["avg_latency_ms"] * item["ios"] for item in metrics_list) / total_ios if total_ios else 0,
                "p99_latency_ms": max((item["p99_latency_ms"] for item in metrics_list), default=0),
                "p999_latency_ms": max((item["p999_latency_ms"] for item in metrics_list), default=0),
            }
            job_bw_values = [float(value) for job in group for key in ("bw_min", "bw_max") if (value := job.get(key)) is not None]
            job_iops_values = [float(value) for job in group for key in ("iops_min", "iops_max") if (value := job.get(key)) is not None]
            avg_bw = metrics["bytes"] / 1024 / 1024
            avg_iops = metrics["iops"]
            bw_min = min(job_bw_values) / 1024 if job_bw_values else avg_bw
            bw_max = max(job_bw_values) / 1024 if job_bw_values else avg_bw
            iops_min = min(job_iops_values) if job_iops_values else avg_iops
            iops_max = max(job_iops_values) if job_iops_values else avg_iops
            errors = int(sum(float(job.get("error") or 0) + _merge_io(job)["errors"] for job in group))
            cpu_percent = max((float(job.get("usr_cpu") or 0) + float(job.get("sys_cpu") or 0) for job in group), default=0)
            utilization_values = [float(job["util"]) for job in group if job.get("util") is not None]
            item = {
                "name": name,
                "label": spec["label"],
                "block_size": spec["bs"],
                "block_size_bytes": _size_bytes(spec["bs"]),
                "numjobs": spec["numjobs"],
                "iodepth": spec["iodepth"],
                "rwmixread": spec["rwmixread"],
                "bssplit": spec["bssplit"],
                "category": spec["category"],
                "bandwidth_mib_s": round(metrics["bytes"] / 1024 / 1024, 2),
                "iops": round(metrics["iops"], 2),
                "avg_latency_ms": round(metrics["avg_latency_ms"], 3),
                "p99_latency_ms": round(metrics["p99_latency_ms"], 3),
                "p999_latency_ms": round(metrics["p999_latency_ms"], 3),
                "total_ios": int(metrics["ios"]),
                "bw_min_mib_s": round(bw_min, 2),
                "bw_max_mib_s": round(bw_max, 2),
                "iops_min": round(iops_min, 2),
                "iops_max": round(iops_max, 2),
                "bw_stability_percent": round((bw_max - bw_min) / avg_bw * 100, 2) if avg_bw else 0,
                "iops_stability_percent": round((iops_max - iops_min) / avg_iops * 100, 2) if avg_iops else 0,
                "sustained_bw_mib_s": round(bw_min, 2) if spec["category"] == "sustained" else None,
                "errors": errors,
                "cpu_percent": round(cpu_percent, 2),
                "device_utilization_percent": round(max(utilization_values), 2) if utilization_values else None,
                "actual_runtime_sec": round(max((float(job.get("runtime") or 0) for job in group), default=0) / 1000, 3),
            }
            if item["block_size_bytes"] == 1024 * 1024:
                item["iops_bw_equivalent"] = True
                item["metrics_note"] = "1 MiB 块大小下，MB/s 与 IOPS 数值相同属于正常换算"
            else:
                item["iops_bw_equivalent"] = False
                item["metrics_note"] = ""
            as_ssd_jobs.append(item)
            as_ssd_summary[name] = item
    return {
        "title": "存储性能测试报告",
        "generated_at": __import__("time").time(),
        "device": {
            "model": metadata.get("device_model") or "未获取",
            "serial": metadata.get("device_serial") or "未获取",
            "filesystem": metadata.get("filesystem") or "文件",
            "source_device": metadata.get("source_device") or options["filename"],
            "mountpoint": metadata.get("mountpoint") or "-",
            "raw_device": metadata.get("raw_device", False),
            "kernel_version": metadata.get("kernel_version") or "未获取",
            "fio_version": metadata.get("fio_version") or payload.get("fio version") or "未获取",
        },
        "parameters": _report_parameters(options, duration_sec),
        "results": {
            "engine_warning": "sync 引擎队列深度限制为 1，QD/并发扫描结果仅作参考" if options["benchmark_mode"] == "as_ssd" and options["ioengine"] == "sync" else "",
            "bandwidth_mib_s": round(merged["bytes"] / 1024 / 1024, 2),
            "iops": round(merged["iops"], 2),
            "read_bandwidth_mib_s": round(merged["read_bytes"] / 1024 / 1024, 2),
            "write_bandwidth_mib_s": round(merged["write_bytes"] / 1024 / 1024, 2),
            "trim_bandwidth_mib_s": round(merged["trim_bytes"] / 1024 / 1024, 2),
            "read_iops": round(merged["read_iops"], 2),
            "write_iops": round(merged["write_iops"], 2),
            "trim_iops": round(merged["trim_iops"], 2),
            "read_total_gib": round(directions["read"]["bytes"] * (jobs[0].get("read", {}).get("runtime") or duration_sec * 1000) / 1000 / 1024 / 1024 / 1024, 3) if jobs else 0,
            "write_total_gib": round(directions["write"]["bytes"] * (jobs[0].get("write", {}).get("runtime") or duration_sec * 1000) / 1000 / 1024 / 1024 / 1024, 3) if jobs else 0,
            "read_avg_latency_ms": round(directions["read"]["avg_latency_ms"], 3),
            "write_avg_latency_ms": round(directions["write"]["avg_latency_ms"], 3),
            "read_p99_latency_ms": round(directions["read"]["p99_latency_ms"], 3),
            "write_p99_latency_ms": round(directions["write"]["p99_latency_ms"], 3),
            "read_p999_latency_ms": round(directions["read"]["p999_latency_ms"], 3),
            "write_p999_latency_ms": round(directions["write"]["p999_latency_ms"], 3),
            "bw_min_mib_s": round(min(bw_values) / 1024, 2) if bw_values else 0,
            "bw_max_mib_s": round(max(bw_values) / 1024, 2) if bw_values else 0,
            "iops_min": round(min(iops_values), 2) if iops_values else 0,
            "iops_max": round(max(iops_values), 2) if iops_values else 0,
            "bw_range": f"{round(min(bw_values) / 1024, 2) if bw_values else 0} ~ {round(max(bw_values) / 1024, 2) if bw_values else 0}",
            "iops_range": f"{round(min(iops_values), 2) if iops_values else 0} ~ {round(max(iops_values), 2) if iops_values else 0}",
            "suite_runtime_sec": round(sum(float(item.get("actual_runtime_sec") or 0) for item in as_ssd_jobs), 3),
            "actual_runtime_sec": round(max((float(job.get("runtime") or 0) for job in jobs), default=0) / 1000, 3),
            "total_ios": int(merged["ios"]),
            "avg_latency_ms": round(merged["avg_latency_ms"], 3),
            "p99_latency_ms": round(merged["p99_latency_ms"], 3),
            "p999_latency_ms": round(merged["p999_latency_ms"], 3),
            "errors": error_count,
            "cpu_percent": round(cpu, 2),
            "device_utilization_percent": round(utilization, 2) if utilization is not None else None,
            "exit_code": 0 if error_count == 0 else 1,
        },
        "as_ssd": {
            "enabled": options["benchmark_mode"] == "as_ssd",
            "duration_sec": suite_duration_sec(duration_sec, options),
            "size": options["as_ssd_size"],
            "tests": as_ssd_jobs,
            "summary": {
                "seq_read_mib_s": (as_ssd_summary.get("seq-read") or {}).get("bandwidth_mib_s", 0),
                "seq_write_mib_s": (as_ssd_summary.get("seq-write") or {}).get("bandwidth_mib_s", 0),
                "4k_read_mib_s": (as_ssd_summary.get("4k-read") or {}).get("bandwidth_mib_s", 0),
                "4k_write_mib_s": (as_ssd_summary.get("4k-write") or {}).get("bandwidth_mib_s", 0),
                "random_read_mib_s": (as_ssd_summary.get("random-read") or {}).get("bandwidth_mib_s", 0),
                "random_write_mib_s": (as_ssd_summary.get("random-write") or {}).get("bandwidth_mib_s", 0),
                "random_read_iops": (as_ssd_summary.get("random-read") or {}).get("iops", 0),
                "random_write_iops": (as_ssd_summary.get("random-write") or {}).get("iops", 0),
                "access_time_ms": (as_ssd_summary.get("random-read") or {}).get("avg_latency_ms", 0),
                "mixed_70_iops": (as_ssd_summary.get("mixed-70") or {}).get("iops", 0),
                "mixed_50_iops": (as_ssd_summary.get("mixed-50") or {}).get("iops", 0),
                "mixed_30_iops": (as_ssd_summary.get("mixed-30") or {}).get("iops", 0),
                "combined_bandwidth_mib_s": (as_ssd_summary.get("combined") or {}).get("bandwidth_mib_s", 0),
                "combined_iops": (as_ssd_summary.get("combined") or {}).get("iops", 0),
                "sustained_write_mib_s": (as_ssd_summary.get("sustained-write") or {}).get("bandwidth_mib_s", 0),
                "sustained_write_min_mib_s": (as_ssd_summary.get("sustained-write") or {}).get("sustained_bw_mib_s", 0),
                "max_p99_latency_ms": max((item.get("p99_latency_ms") or 0 for item in as_ssd_jobs), default=0),
                "max_p999_latency_ms": max((item.get("p999_latency_ms") or 0 for item in as_ssd_jobs), default=0),
                "total_errors": sum(int(item.get("errors") or 0) for item in as_ssd_jobs),
            },
        },
        "raw_fio": payload if payload else None,
    }
