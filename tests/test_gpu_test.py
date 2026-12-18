from xibmc.gpu_test import build_report


def test_gpu_burn_report_aggregates_each_device():
    log = "GPU 0:OK\nGPU 1:FAILED\nIteration 12\n"
    metrics = [
        {"gpus": [
            {"index": 0, "utilization": 95, "memory_used_mb": 1000, "memory_total_mb": 2000, "temperature_c": 60, "power_draw_w": 200},
            {"index": 1, "utilization": 90, "memory_used_mb": 900, "memory_total_mb": 2000, "temperature_c": 65, "power_draw_w": 210},
        ]},
        {"gpus": [
            {"index": 0, "utilization": 99, "memory_used_mb": 1100, "memory_total_mb": 2000, "temperature_c": 62, "power_draw_w": 220},
            {"index": 1, "utilization": 92, "memory_used_mb": 950, "memory_total_mb": 2000, "temperature_c": 67, "power_draw_w": 215},
        ]},
    ]
    report = build_report(log, metrics, 120, 1)
    assert report["parameters"]["iterations"] == 12
    assert report["results"]["failed_devices"] == [1]
    assert report["results"]["device_count"] == 2
    assert report["devices"][0]["avg_utilization_percent"] == 97
    assert report["devices"][0]["max_temperature_c"] == 62
    assert report["devices"][1]["status"] == "FAILED"
