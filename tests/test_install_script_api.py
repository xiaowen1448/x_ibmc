"""自动化安装脚本生成接口（preview / save）与装机默认值扩展。"""

import pytest
from fastapi.testclient import TestClient

from xibmc.api.app import create_app
from xibmc.pxe_local import profiles, service


@pytest.fixture
def client(tmp_path, monkeypatch):
    from xibmc import storage
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return TestClient(create_app())


@pytest.fixture
def images_root(tmp_path, monkeypatch):
    from xibmc.pxe_local import image_versions as iv
    from xibmc.pxe_local import iso_extractor
    root = tmp_path / "images"
    root.mkdir()
    monkeypatch.setattr(iv, "IMAGES_ROOT", root)
    monkeypatch.setattr(iso_extractor, "IMAGES_ROOT", root)
    return root


STRUCTURED = {
    "method": "structured",
    "disks": ["sda"],
    "partitions": [
        {"mount": "/boot", "size_mb": 1024, "fstype": "xfs"},
        {"mount": "swap", "size_mb": 4096},
        {"mount": "/", "size_mb": 0},
    ],
}


# ------------------------------------------------------------ preview

def test_preview_kickstart_with_partitions_and_password(client):
    body = client.post("/api/pxe-local/install-script/preview", json={
        "os_id": "centos-7.9",
        "hostname": "node1",
        "admin_password": "S3cret!Pass",
        "partition_plan": STRUCTURED,
    }).json()

    assert body["ok"] is True
    assert body["config_type"] == "kickstart"
    assert body["filename"] == "centos-7.9-ks"
    assert "part /boot --fstype=xfs --size=1024" in body["content"]
    assert "clearpart --all --initlabel --drives=sda" in body["content"]
    # 密码是哈希，不明文
    assert "S3cret!Pass" not in body["content"]
    assert "rootpw --iscrypted $6$" in body["content"]


def test_preview_autoinstall(client):
    body = client.post("/api/pxe-local/install-script/preview", json={
        "os_id": "ubuntu-24.04",
        "hostname": "node1",
        "admin_password": "S3cret!Pass",
        "partition_plan": STRUCTURED,
    }).json()

    assert body["config_type"] == "autoinstall"
    assert body["filename"] == "ubuntu-24.04-user-data"
    assert "storage:" in body["content"]
    assert "config:" in body["content"]


def test_preview_preseed(client):
    body = client.post("/api/pxe-local/install-script/preview", json={
        "os_id": "debian-12",
        "hostname": "node1",
        "admin_password": "S3cret!Pass",
        "partition_plan": STRUCTURED,
    }).json()

    assert body["config_type"] == "preseed"
    assert "partman-auto/expert_recipe" in body["content"]


def test_preview_windows_warns_plaintext_password(client):
    body = client.post("/api/pxe-local/install-script/preview", json={
        "os_id": "win-srv-2022",
        "hostname": "node1",
        "admin_password": "P@ssw0rd",
        "partition_plan": STRUCTURED,
    }).json()

    assert body["config_type"] == "autounattend"
    assert any("明文" in w for w in body["warnings"])


def test_preview_does_not_write_files(client, monkeypatch, tmp_path):
    root = tmp_path / "unattended"
    monkeypatch.setattr(service, "UNATTENDED_ROOT", root)
    client.post("/api/pxe-local/install-script/preview", json={
        "os_id": "centos-7.9", "hostname": "node1",
        "admin_password": "x", "partition_plan": STRUCTURED})

    assert not root.exists() or list(root.iterdir()) == []


def test_preview_rejects_invalid_partition(client):
    res = client.post("/api/pxe-local/install-script/preview", json={
        "os_id": "centos-7.9", "hostname": "node1",
        "admin_password": "x",
        "partition_plan": {"method": "structured", "partitions": [
            {"mount": "/", "size_mb": 0},
            {"mount": "/home", "size_mb": 0},
        ]},
    })
    assert res.status_code == 400
    assert "分区定义不合法" in res.json()["detail"]


def test_preview_requires_os(client):
    res = client.post("/api/pxe-local/install-script/preview", json={
        "hostname": "node1", "admin_password": "x"})
    assert res.status_code == 400


def test_preview_unknown_iso(client):
    res = client.post("/api/pxe-local/install-script/preview", json={
        "iso_id": 99999, "hostname": "node1", "admin_password": "x"})
    assert res.status_code == 404


def test_preview_uses_saved_defaults_when_password_blank(client):
    profiles.save_defaults({"admin_password": "Default@123", "username": "ops"})

    body = client.post("/api/pxe-local/install-script/preview", json={
        "os_id": "centos-7.9", "hostname": "node1",
        "partition_plan": STRUCTURED}).json()

    assert "user --name=ops" in body["content"]


# ------------------------------------------------------------ save

def test_save_writes_versioned_answer_file(client, monkeypatch, tmp_path):
    root = tmp_path / "unattended"
    monkeypatch.setattr(service, "UNATTENDED_ROOT", root)

    body = client.post("/api/pxe-local/install-script/save", json={
        "os_id": "ubuntu-24.04",
        "hostname": "node1",
        "admin_password": "S3cret!Pass",
        "partition_plan": STRUCTURED,
    }).json()

    assert body["ok"] is True
    assert body["filename"] == "ubuntu-24.04-user-data"
    assert body["path"] == str(root / "ubuntu-24.04-user-data")
    assert "/pxe/unattended/ubuntu-24.04-user-data" in body["url"]
    assert (root / "ubuntu-24.04-user-data").is_file()


def test_saved_file_is_found_by_menu_version_lookup(client, monkeypatch, tmp_path):
    """写盘后菜单要能按版本化命名找到它（W2 的 _guess_unattended）。"""
    from xibmc.pxe_local import menu as menu_mod
    root = tmp_path / "unattended"
    monkeypatch.setattr(service, "UNATTENDED_ROOT", root)

    client.post("/api/pxe-local/install-script/save", json={
        "os_id": "ubuntu-24.04", "hostname": "node1",
        "admin_password": "x", "partition_plan": STRUCTURED})

    assert (root / "ubuntu-24.04-user-data").is_file()
    assert menu_mod._guess_unattended(
        "ubuntu-24.04", [p.name for p in root.iterdir()]) == \
        "ubuntu-24.04-user-data"


def test_save_kickstart_naming(client, monkeypatch, tmp_path):
    root = tmp_path / "unattended"
    monkeypatch.setattr(service, "UNATTENDED_ROOT", root)
    body = client.post("/api/pxe-local/install-script/save", json={
        "os_id": "centos-7.9", "hostname": "node1",
        "admin_password": "x", "partition_plan": STRUCTURED}).json()
    assert body["filename"] == "centos-7.9-ks"
    assert (root / "centos-7.9-ks").is_file()


# ------------------------------------------------------------ defaults 扩展

def test_defaults_roundtrip_partition_plan_and_username(client):
    put = client.put("/api/pxe-local/provision/defaults", json={
        "partition_plan": STRUCTURED,
        "username": "ops",
    }).json()

    assert put["ok"] is True
    assert put["defaults"]["partition_plan"] == STRUCTURED
    assert put["defaults"]["username"] == "ops"
    # 密码不明文回显
    assert "admin_password" not in put["defaults"]
    assert put["defaults"]["has_admin_password"] is True


def test_defaults_reject_invalid_partition(client):
    res = client.put("/api/pxe-local/provision/defaults", json={
        "partition_plan": {"method": "structured", "partitions": [
            {"mount": "/", "size_mb": 100, "kind": "logvol"},
        ]}})
    assert res.status_code == 400
    assert "分区定义不合法" in res.json()["detail"]


def test_defaults_blank_password_keeps_old(client):
    client.put("/api/pxe-local/provision/defaults",
               json={"admin_password": "First@123"})
    client.put("/api/pxe-local/provision/defaults",
               json={"admin_password": "", "timezone": "UTC"})

    got = client.get("/api/pxe-local/provision/defaults").json()["defaults"]
    assert got["timezone"] == "UTC"
    assert got["has_admin_password"] is True


def test_profile_uses_structured_partition_plan(client):
    from xibmc import storage
    storage.init_db()
    profiles.save_defaults({"partition_plan": STRUCTURED, "username": "ops"})

    from xibmc.pxe_local import machines
    machines.registry().upsert("SN-TEST", {"device_label": "node1", "os_id": "centos-7.9"})
    profile = profiles.profile_for("SN-TEST")

    assert profile is not None
    part = profile.partition()
    assert part["method"] == "structured"
    assert part["partitions"][0]["mount"] == "/boot"
    assert profile.username == "ops"
