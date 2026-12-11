"""三阶段安装接口的回归测试。

背景：以前 ``POST /three-stage-install`` 对不存在的 BMC 也会先建任务、返回 200，
异常只在后台任务里抛出，而 ``asyncio.create_task`` 的返回值被丢掉，
最终只在服务日志里留一句 ``Task exception was never retrieved``——
页面上看到的是"任务创建成功"，任务列表里才是 failed，没法定位。

这里锁死两件事：
1. BMC 不存在时接口直接 400，不建任务、不起后台任务；
2. 后台任务句柄被持有，异常经 done 回调完整落日志（含堆栈）。
"""

import asyncio
import logging
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.api.routes import tasks as tasks_routes            # noqa: E402


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def client(temp_db):
    from fastapi.testclient import TestClient
    return TestClient(create_app())


_PAYLOAD = {
    "bmc_ids": ["no-such-bmc"],
    "hostname": "smoke-node",
    "os_id": "ubuntu-22.04",
    "pe_iso_name": "linux_pe.iso",
    "raid_config": {"level": "5", "drives": ["0:0", "0:1"], "volume_name": "RAID_Volume"},
    "iso_name": "ubuntu-22.04.iso",
    "admin_password": "Admin@123",
    "network": {"dhcp": True},
    "timezone": "Asia/Shanghai",
}


def test_three_stage_rejects_unknown_bmc(client):
    before = len(storage.list_tasks(100, "three_stage_install"))
    res = client.post("/api/three-stage-install", json=_PAYLOAD)
    assert res.status_code == 400
    assert "no-such-bmc" in res.json()["detail"]
    # 不该留下任何任务，也不该起后台任务
    assert len(storage.list_tasks(100, "three_stage_install")) == before
    assert tasks_routes._BG_TASKS == set()


def test_three_stage_accepts_known_bmc(client):
    import time
    bmc = storage.add_bmc({"name": "ok", "host": "10.0.0.1", "vendor": "mock",
                           "username": "admin", "password": "admin"})
    res = client.post("/api/three-stage-install",
                      json={**_PAYLOAD, "bmc_ids": [bmc["id"]]})
    assert res.status_code == 200
    task = res.json()
    assert task["kind"] == "three_stage_install" and task["status"] == "pending"

    # 后台任务确实被拉起：状态会离开 pending（mock 适配器跑得很快，
    # 结束时句柄已从 _BG_TASKS 移除，所以不能断言集合非空）
    for _ in range(100):
        current = storage.get_task(task["id"])
        if current and current["status"] != "pending":
            break
        time.sleep(0.02)
    assert current is not None and current["status"] in ("running", "success", "failed")


def test_bg_task_error_is_logged_not_swallowed(caplog):
    """后台任务抛异常时必须落日志（含堆栈），而不是被 asyncio 静默丢弃。"""

    async def _boom():
        raise ValueError("boom-from-background")

    async def _drive():
        tasks_routes._spawn_task(_boom())
        await asyncio.sleep(0.05)

    with caplog.at_level(logging.ERROR, logger="xibmc.api.routes.tasks"):
        asyncio.run(_drive())

    assert any("后台任务异常" in r.message and r.exc_info for r in caplog.records)
    # 句柄跑完即从集合里移除，不会无限增长
    assert tasks_routes._BG_TASKS == set()


def test_bg_task_cancelled_is_not_an_error(caplog):
    async def _never():
        await asyncio.sleep(3600)

    async def _drive():
        task = tasks_routes._spawn_task(_never())
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0.05)

    with caplog.at_level(logging.ERROR, logger="xibmc.api.routes.tasks"):
        asyncio.run(_drive())
    assert not [r for r in caplog.records if "后台任务异常" in r.message]
