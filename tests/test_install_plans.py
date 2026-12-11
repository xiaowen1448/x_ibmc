"""装机方案（install-plans）CRUD、解析优先级，以及装机渲染接入后的回归保护。"""

import pytest
from fastapi.testclient import TestClient

from xibmc.api.app import create_app
from xibmc.pxe_local import install_plans, profiles
from xibmc.pxe_local.machines import registry


@pytest.fixture
def db(tmp_path, monkeypatch):
    """隔离的临时库。

    必须把 storage.DB_PATH 在这里就指走：autouse 的 clean_settings 依赖本
    fixture，否则清理会作用到开发机上的 data/xibmc.db——曾把线上已保存的
    装机方案全部删掉、并把 plan_bindings 清成空串。
    """
    from xibmc import storage
    path = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", path)
    storage.init_db()
    return path


@pytest.fixture
def client(db):
    return TestClient(create_app())


@pytest.fixture(autouse=True)
def clean_settings(db):
    """每个用例前后清掉方案与绑定，避免互相污染。

    依赖 db：先确保 storage.DB_PATH 已指向临时库，再执行清理。
    """
    from xibmc import storage

    def _clear() -> None:
        for row in storage.list_pxe_install_plans():
            storage.delete_pxe_install_plan(row["id"])
        storage.set_setting(install_plans.BINDING_KEY, "")

    _clear()
    yield
    _clear()


STRUCTURED = {
    "method": "structured",
    "disks": ["sda"],
    "wipe": True,
    "partitions": [
        {"mount": "/boot", "size_mb": 1024, "fstype": "xfs", "kind": "part"},
        {"mount": "/", "size_mb": 0, "fstype": "xfs", "kind": "part"},
    ],
}


def _make(client, **over):
    body = {
        "name": "ubuntu-24.04-静态",
        "os_type": "ubuntu",
        "version": "24.04",
        "partition_plan": STRUCTURED,
        "admin_password": "Ubuntu@2026",
        "username": "ops",
        "timezone": "Asia/Shanghai",
        "dns": "192.168.1.10",
        "network": {
            "dhcp": False, "ip": "192.168.1.50", "mask": "255.255.255.0",
            "gateway": "192.168.1.1", "dns": "192.168.1.10",
        },
    }
    body.update(over)
    res = client.post("/api/pxe-local/install-plans", json=body)
    assert res.status_code == 200, res.text
    return res.json()["plan"]


# ------------------------------------------------------------ 归一化

def test_normalize_os_type():
    assert install_plans.normalize_os_type("ubuntu-24.04") == "ubuntu"
    assert install_plans.normalize_os_type("Ubuntu Desktop") == "ubuntu"
    assert install_plans.normalize_os_type("windows-server-2012") == "windows"
    assert install_plans.normalize_os_type("") == ""


def test_os_type_from_os_id():
    assert install_plans.os_type_from_os_id("ubuntu-24.04")[0] == "ubuntu"
    assert install_plans.os_type_from_os_id("centos-7.9")[0] == "centos"
    assert install_plans.os_type_from_os_id("openeuler")[0] == "openeuler"
    assert install_plans.os_type_from_os_id("") == ("", "")


# ------------------------------------------------------------ CRUD

def test_plan_crud_and_password_masking(client):
    plan = _make(client)
    assert plan["has_admin_password"] is True
    assert "admin_password" not in plan
    assert "admin_password_enc" not in plan

    listed = client.get("/api/pxe-local/install-plans").json()["items"]
    assert [p["id"] for p in listed] == [plan["id"]]

    got = client.get(f"/api/pxe-local/install-plans/{plan['id']}").json()["plan"]
    assert got["name"] == plan["name"]

    updated = client.put(
        f"/api/pxe-local/install-plans/{plan['id']}", json={"name": "改名"}
    ).json()["plan"]
    assert updated["name"] == "改名"
    # 密码留空 → 仍然有密码（不被清掉）
    assert updated["has_admin_password"] is True

    assert client.delete(f"/api/pxe-local/install-plans/{plan['id']}").status_code == 200
    assert client.get("/api/pxe-local/install-plans").json()["items"] == []


def test_plan_rejects_bad_partition(client):
    res = client.post("/api/pxe-local/install-plans", json={
        "name": "坏分区",
        "os_type": "ubuntu",
        "partition_plan": {"method": "structured", "partitions": [{"mount": "/"}]},
    })
    assert res.status_code == 400
    assert "分区定义不合法" in res.json()["detail"]


def test_plan_requires_name_and_os_type(client):
    assert client.post("/api/pxe-local/install-plans", json={"os_type": "ubuntu"}).status_code == 400
    assert client.post("/api/pxe-local/install-plans", json={"name": "x"}).status_code == 400


def test_default_plan_is_unique(client):
    a = _make(client, name="a", is_default=True)
    b = _make(client, name="b", is_default=True)
    rows = {p["id"]: p["is_default"] for p in client.get("/api/pxe-local/install-plans").json()["items"]}
    assert rows[b["id"]] is True
    assert rows[a["id"]] is False
    marked = client.post(f"/api/pxe-local/install-plans/{a['id']}/default").json()["plan"]
    assert marked["is_default"] is True
    rows = {p["id"]: p["is_default"] for p in client.get("/api/pxe-local/install-plans").json()["items"]}
    assert rows[a["id"]] is True and rows[b["id"]] is False


def test_delete_plan_drops_binding(client):
    plan = _make(client)
    client.put("/api/pxe-local/provision/plan-bindings", json={"ubuntu": plan["id"]})
    assert install_plans.bindings() == {"ubuntu": plan["id"]}
    client.delete(f"/api/pxe-local/install-plans/{plan['id']}")
    assert install_plans.bindings() == {}


def test_bindings_ignore_unknown_plan(client):
    res = client.put("/api/pxe-local/provision/plan-bindings", json={"ubuntu": 99999})
    assert res.json()["bindings"] == {}


# ------------------------------------------------------------ 解析优先级

def test_resolve_prefers_binding(client):
    exact = _make(client, name="exact", version="24.04")
    general = _make(client, name="general", version="")
    client.put("/api/pxe-local/provision/plan-bindings", json={"ubuntu": general["id"]})
    assert install_plans.resolve("ubuntu", "24.04")["name"] == "general"
    assert install_plans.resolve("ubuntu", "22.04")["name"] == "general"


def test_resolve_version_then_general(client):
    exact = _make(client, name="exact", version="24.04")
    _make(client, name="general", version="")
    assert install_plans.resolve("ubuntu", "24.04")["name"] == "exact"
    assert install_plans.resolve("ubuntu", "22.04")["name"] == "general"


def test_resolve_falls_back_to_default_plan(client):
    _make(client, name="ubuntu-24", os_type="ubuntu", version="24.04")
    default = _make(client, name="兜底", os_type="centos", version="", is_default=True)
    assert install_plans.resolve("kylin", "v10")["name"] == "兜底"
    assert install_plans.resolve("kylin", "v10")["id"] == default["id"]


def test_resolve_returns_none_without_plans(client):
    assert install_plans.resolve("ubuntu", "24.04") is None
    assert install_plans.effective("ubuntu", "24.04") == profiles.defaults()


def test_disabled_plan_is_skipped(client):
    plan = _make(client, enabled=False)
    assert install_plans.resolve("ubuntu", "24.04") is None


# ------------------------------------------------------------ effective 合并

def test_effective_merges_plan_over_globals(client):
    _make(client)
    eff = install_plans.effective("ubuntu", "24.04")
    assert eff["admin_password"] == "Ubuntu@2026"
    assert eff["username"] == "ops"
    assert eff["timezone"] == "Asia/Shanghai"
    assert eff["dns"] == "192.168.1.10"
    assert eff["partition_plan"]["partitions"]
    assert eff["plan_network"]["ip"] == "192.168.1.50"
    assert eff["plan_id"]


# ------------------------------------------------------------ MachineProfile 接入

def _mk_machine(serial, os_id, **extra):
    data = {"device_label": serial.lower(), "hostname": serial.lower(), "os_id": os_id}
    data.update(extra)
    return registry().upsert(serial, data)


def test_profile_uses_plan_for_partition_password_network(client):
    _make(client)
    _mk_machine("SN-UBU", "ubuntu-24.04")

    p = profiles.profile_for("SN-UBU")
    assert p is not None
    assert p.admin_password == "Ubuntu@2026"
    assert p.username == "ops"
    assert p.partition()["method"] == "structured"
    assert len(p.partition()["partitions"]) == 2
    assert p.network() == {
        "dhcp": False, "ip": "192.168.1.50", "mask": "255.255.255.0",
        "gateway": "192.168.1.1", "dns1": "192.168.1.10",
    }
    assert p.plan_name == "ubuntu-24.04-静态"


def test_profile_without_plan_matches_legacy_behaviour(client):
    """没建方案时，渲染结果必须和引入方案前一致（回归保护）。"""
    _mk_machine("SN-NOPLAN", "esxi")
    p = profiles.profile_for("SN-NOPLAN")
    assert p.plan_id == 0
    assert p.plan_name == ""
    assert p.admin_password == profiles.defaults()["admin_password"]
    assert p.partition() == {"method": "automatic"}
    assert p.network() == {"dhcp": True}


def test_profile_archive_static_ip_wins_over_plan(client):
    _make(client)
    _mk_machine("SN-IP", "ubuntu-24.04", mg_ip="10.0.0.7",
                mg_mask="255.255.0.0", mg_gw="10.0.0.1")
    p = profiles.profile_for("SN-IP")
    assert p.network()["ip"] == "10.0.0.7"
    assert p.network()["mask"] == "255.255.0.0"
    # 密码仍然来自方案
    assert p.admin_password == "Ubuntu@2026"


def test_profile_picks_plan_per_os(client):
    _make(client, name="ubu", os_type="ubuntu", version="24.04", admin_password="U@2026x")
    _make(client, name="cen", os_type="centos", version="", admin_password="C@2026x",
          partition_plan={"method": "automatic"})
    _mk_machine("SN-A", "ubuntu-24.04")
    _mk_machine("SN-B", "centos-7.9")

    assert profiles.profile_for("SN-A").admin_password == "U@2026x"
    assert profiles.profile_for("SN-B").admin_password == "C@2026x"
    assert profiles.profile_for("SN-B").partition() == {"method": "automatic"}


def test_summary_exposes_plan(client):
    _make(client)
    _mk_machine("SN-SUM", "ubuntu-24.04")
    summary = profiles.profile_for("SN-SUM").summary()
    assert summary["plan_name"] == "ubuntu-24.04-静态"
    assert summary["plan_id"]


# ------------------------------------------------------------ 接口：按方案预览

def test_preview_script_by_plan(client):
    plan = _make(client, script_os_id="centos-7.9")
    res = client.post("/api/pxe-local/install-plans/preview-script", json={
        "plan_id": plan["id"],
        "hostname": "node-1",
    })
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["content"]
    assert body["os_id"] == "centos-7.9"


def test_preview_script_by_plan_requires_id(client):
    res = client.post("/api/pxe-local/install-plans/preview-script", json={})
    assert res.status_code == 400


def test_preview_raid_by_plan(client):
    plan = _make(client, raid_spec={
        "level": "raid5", "drives": ["0:0", "0:1", "0:2"], "tool": "storcli",
    })
    res = client.post("/api/pxe-local/install-plans/preview-raid", json={"plan_id": plan["id"]})
    assert res.status_code == 200, res.text
    assert "storcli" in res.json()["pre_script"]


def test_preview_raid_by_plan_requires_spec(client):
    plan = _make(client)
    res = client.post("/api/pxe-local/install-plans/preview-raid", json={"plan_id": plan["id"]})
    assert res.status_code == 400
    assert "RAID" in res.json()["detail"]


def test_save_install_script_accepts_plan_id(client, tmp_path, monkeypatch):
    from xibmc.pxe_local import service as svc
    out = tmp_path / "unattended"
    out.mkdir()
    monkeypatch.setattr(svc, "UNATTENDED_ROOT", out)

    plan = _make(client, script_os_id="centos-7.9")
    res = client.post("/api/pxe-local/install-script/save", json={
        "plan_id": plan["id"], "hostname": "node-1",
    })
    assert res.status_code == 200, res.text
    assert (out / res.json()["filename"]).exists()


def test_duplicate_plan_name_returns_400_not_500(client):
    """方案名唯一：重名要回 400 让页面提示，不能 500 + traceback。"""
    _make(client, name="重名方案")
    res = client.post("/api/pxe-local/install-plans", json={
        "name": "重名方案", "os_type": "ubuntu", "version": "24.04",
    })
    assert res.status_code == 400, res.text
    assert "已存在" in res.json()["detail"]
