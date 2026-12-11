"""清理历史客户端记录（客户端与监控 → 删除历史记录）的回归测试。

覆盖 registry.purge 的语义（离线清理 / 天数过滤 / 拒绝无租约清理 / 清空）
与 POST /api/pxe-local/clients/purge 的路由行为。
"""

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.api.routes import local_pxe                        # noqa: E402
from xibmc.pxe_local import client_registry                   # noqa: E402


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


def _make_client(mac: str, ip: str, last_boot_at: str = "2026-11-03T00:00:00+00:00",
                 boot_count: int = 1) -> None:
    storage.upsert_pxe_client(mac, {
        "ip_address": ip, "group_name": "default", "install_status": "unknown",
        "boot_count": boot_count, "last_boot_at": last_boot_at,
    })


class _LeaseStub:
    """最小租约快照桩：snapshot() 返回不过期的行即在线。"""

    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def snapshot(self) -> list[dict]:
        return self._rows


class _ManagerStub:
    def __init__(self, lease) -> None:
        self.lease = lease


# ------------------------- registry.purge 单元测试 -------------------------

class TestPurge:
    def test_offline_deleted_online_kept(self, temp_db):
        _make_client("aa:bb:cc:dd:ee:01", "10.0.0.1")     # 在线
        _make_client("aa:bb:cc:dd:ee:02", "10.0.0.2")     # 离线
        _make_client("aa:bb:cc:dd:ee:03", "10.0.0.3")     # 离线
        reg = client_registry.registry()
        result = reg.purge(online_macs={"aa:bb:cc:dd:ee:01"})
        assert result["ok"] is True
        assert result["deleted"] == 2
        assert result["kept"] == 1
        left = {r["mac"] for r in storage.list_pxe_clients()}
        assert left == {"aa:bb:cc:dd:ee:01"}

    def test_expired_lease_counts_as_offline(self, temp_db):
        _make_client("aa:bb:cc:dd:ee:01", "10.0.0.1")
        reg = client_registry.registry()
        # 租约已过期 → 视为离线 → 删除
        result = reg.purge(online_macs=set())
        assert result["deleted"] == 1

    def test_refuses_without_lease_info(self, temp_db):
        _make_client("aa:bb:cc:dd:ee:01", "10.0.0.1")
        reg = client_registry.registry()
        result = reg.purge(online_macs=None)
        assert result["ok"] is False
        assert result["deleted"] == 0
        assert len(storage.list_pxe_clients()) == 1   # 一条不动

    def test_older_than_days_keeps_recent(self, temp_db):
        from datetime import datetime, timedelta, timezone
        recent = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
        _make_client("aa:bb:cc:dd:ee:01", "10.0.0.1", last_boot_at=recent)
        _make_client("aa:bb:cc:dd:ee:02", "10.0.0.2",
                     last_boot_at="2025-01-01T00:00:00+00:00")   # 老记录
        reg = client_registry.registry()
        result = reg.purge(online_macs=set(), older_than_days=7)
        assert result["deleted"] == 1
        left = {r["mac"] for r in storage.list_pxe_clients()}
        assert left == {"aa:bb:cc:dd:ee:01"}            # 刚下线的不删

    def test_include_all_wipes_everything(self, temp_db):
        _make_client("aa:bb:cc:dd:ee:01", "10.0.0.1")
        _make_client("aa:bb:cc:dd:ee:02", "10.0.0.2")
        reg = client_registry.registry()
        result = reg.purge(include_all=True)
        assert result["ok"] is True
        assert result["deleted"] == 2
        assert storage.list_pxe_clients() == []

    def test_no_history_noop(self, temp_db):
        reg = client_registry.registry()
        result = reg.purge(online_macs=set())
        assert result["ok"] is True and result["deleted"] == 0

    def test_purge_clears_throttle_cache(self, temp_db):
        reg = client_registry.registry()
        reg.observe("aa:bb:cc:dd:ee:01", "10.0.0.1")     # 入库 + 进节流缓存
        assert "aa:bb:cc:dd:ee:01" in reg._seen
        reg.purge(include_all=True)
        assert "aa:bb:cc:dd:ee:01" not in reg._seen


# ------------------------- 注册表只收 PXE 客户端 -------------------------

class TestRegistryOnlyPxe:
    def test_plain_dhcp_device_not_registered(self, temp_db):
        """普通 DHCP 设备只进租约表，不进入客户端注册表。

        否则网段上的手机 / 电脑 / 路由器会因 DHCP 广播不断写进注册表，
        「删除历史记录」清掉后还会再长回来。
        """
        from xibmc.pxe_local.dhcp import LeaseStore
        lease = LeaseStore(pool_start="10.0.0.1", pool_end="10.0.0.10",
                           subnet_mask="255.255.255.0", lease_seconds=60,
                           persist=lambda payload: None)
        lease.note_client("aa:bb:cc:dd:ee:01", "10.0.0.5", "pc", "bios",
                          registry=False)
        assert storage.list_pxe_clients() == []                 # 注册表不收
        assert any(l["mac"] == "aa:bb:cc:dd:ee:01"
                   for l in lease.snapshot())                   # 租约表照常收

        lease.note_client("aa:bb:cc:dd:ee:02", "10.0.0.6", "srv", "bios")
        assert [r["mac"] for r in storage.list_pxe_clients()] == ["aa:bb:cc:dd:ee:02"]


# ------------------------- API 测试 -------------------------

class TestPurgeApi:
    def test_offline_mode_via_api(self, client, monkeypatch):
        _make_client("aa:bb:cc:dd:ee:01", "10.0.0.1")     # 在线（租约未过期）
        _make_client("aa:bb:cc:dd:ee:02", "10.0.0.2")     # 离线
        monkeypatch.setattr(local_pxe, "manager", lambda: _ManagerStub(_LeaseStub([
            {"mac": "aa:bb:cc:dd:ee:01", "ip": "10.0.0.1", "expired": False},
        ])))
        resp = client.post("/api/pxe-local/clients/purge", json={"mode": "offline"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True and body["deleted"] == 1
        left = {r["mac"] for r in storage.list_pxe_clients()}
        assert left == {"aa:bb:cc:dd:ee:01"}
        assert body["items"] and body["groups"]          # 顺手带回刷新数据

    def test_offline_mode_without_lease_returns_409(self, client, monkeypatch):
        _make_client("aa:bb:cc:dd:ee:01", "10.0.0.1")
        monkeypatch.setattr(local_pxe, "manager", lambda: _ManagerStub(None))
        resp = client.post("/api/pxe-local/clients/purge", json={"mode": "offline"})
        assert resp.status_code == 409
        assert len(storage.list_pxe_clients()) == 1      # 拒绝执行，数据不动

    def test_all_mode_via_api(self, client, monkeypatch):
        _make_client("aa:bb:cc:dd:ee:01", "10.0.0.1")
        _make_client("aa:bb:cc:dd:ee:02", "10.0.0.2")
        monkeypatch.setattr(local_pxe, "manager", lambda: _ManagerStub(None))
        resp = client.post("/api/pxe-local/clients/purge", json={"mode": "all"})
        assert resp.status_code == 200
        assert resp.json()["deleted"] == 2
        assert storage.list_pxe_clients() == []

    def test_bad_mode_rejected(self, client, monkeypatch):
        monkeypatch.setattr(local_pxe, "manager", lambda: _ManagerStub(_LeaseStub([])))
        resp = client.post("/api/pxe-local/clients/purge", json={"mode": "nope"})
        assert resp.status_code == 400
