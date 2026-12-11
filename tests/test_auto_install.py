"""操作系统自动安装：家族总览 / 脚本库 CRUD / 菜单↔ISO 对应核查的回归测试。

对应「无人值守自动安装」需求：按 OS 家族配应答脚本、引导菜单条目与
ISO 一一对应。menu-iso-map 是后来加的核查接口——现场真实发生过
「旧前端保存了一个缺 2 个 ISO 的默认模板，客户端菜单少两条」，
双向孤儿检测就是为这个存在的。
"""

import json
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.pxe_local import service as pxe_service            # noqa: E402


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def unattended(tmp_path, monkeypatch):
    """隔离的无人值守脚本目录：ubuntu 版本化 + centos 家族默认 + meta-data。"""
    root = tmp_path / "unattended"
    root.mkdir()
    (root / "ubuntu-24.04-user-data").write_text(
        "#cloud-config\nautoinstall:\n  version: 1\n", encoding="utf-8")
    (root / "centos.ks").write_text("install\n", encoding="utf-8")
    (root / "meta-data").write_text("instance-id: iid\n", encoding="utf-8")
    monkeypatch.setattr(pxe_service, "UNATTENDED_ROOT", root)
    return root


@pytest.fixture()
def client(temp_db, unattended):
    from fastapi.testclient import TestClient
    return TestClient(create_app())


def _register(filename: str, family: str, version: str = "") -> int:
    from xibmc.pxe_local import iso_catalog
    rec = iso_catalog.ISOCatalog().register_iso(filename)
    iso_catalog.ISOCatalog().import_iso(rec.id)
    # register/import 不改家族版本，直接补字段
    from xibmc import storage as st
    with st._db() as conn:  # noqa: SLF001
        conn.execute("UPDATE pxe_isos SET os_family=?, version=? WHERE id=?",
                     (family, version, rec.id))
    return rec.id


# ---------------------------------------------------------- 家族总览

def test_overview_groups_by_family(client, tmp_path, monkeypatch):
    """总览按 os_type 家族聚合，并给出该家族会用的无人值守脚本。"""
    from xibmc.pxe_local import iso_catalog
    # 打类方法：路由自己 new ISOCatalog()，打实例不影响它
    monkeypatch.setattr(iso_catalog.ISOCatalog, "ready_isos", lambda self: [
        iso_catalog.ISORecord(id=1, filename="ubuntu-24.04.iso",
                              os_family="ubuntu", version="24.04",
                              display_name="Ubuntu 24.04"),
        iso_catalog.ISORecord(id=2, filename="centos-7.iso",
                              os_family="centos", version="",
                              display_name="CentOS 7"),
    ])
    res = client.get("/api/pxe-local/auto-install/overview")
    assert res.status_code == 200
    fams = {f["family"]: f for f in res.json()["families"]}
    assert set(fams) == {"ubuntu", "centos"}
    assert fams["ubuntu"]["answer_files"] == ["ubuntu-24.04-user-data"]
    assert fams["ubuntu"]["answer_ready"] is True
    assert fams["centos"]["answer_files"] == ["centos.ks"]
    # 内核参数预览按家族给（RHEL 系带 sendmac/sendsn）
    assert "inst.repo=" in fams["centos"]["kernel_preview"]
    assert "inst.ks.sendmac" in fams["centos"]["kernel_preview"]
    assert "ds=nocloud-net" in fams["ubuntu"]["kernel_preview"]


def test_overview_flags_missing_script(client, monkeypatch):
    """家族有 ISO 但没有对应脚本 → answer_ready=False（前端要提示补脚本）。"""
    from xibmc.pxe_local import iso_catalog
    monkeypatch.setattr(iso_catalog.ISOCatalog, "ready_isos", lambda self: [
        iso_catalog.ISORecord(id=1, filename="debian-12.iso",
                              os_family="debian", version="12",
                              display_name="Debian 12"),
    ])
    fams = {f["family"]: f
            for f in client.get("/api/pxe-local/auto-install/overview").json()["families"]}
    assert fams["debian"]["answer_ready"] is False
    assert fams["debian"]["expected_names"] == ["preseed.cfg"]


# ---------------------------------------------------------- 脚本库

def test_script_library_crud(client, unattended):
    """脚本库：列表带家族引用 → 新建 → 删除（被引用时给警告）。"""
    listed = client.get("/api/pxe-local/unattended-scripts").json()
    names = {i["name"] for i in listed["items"]}
    assert {"ubuntu-24.04-user-data", "centos.ks", "meta-data"} <= names
    by_name = {i["name"]: i for i in listed["items"]}
    assert by_name["ubuntu-24.04-user-data"]["used_by"] == []
    assert by_name["centos.ks"]["used_by"] == []

    created = client.post("/api/pxe-local/unattended-scripts",
                          json={"name": "rocky.ks", "content": "install\n"})
    assert created.status_code == 200
    assert (unattended / "rocky.ks").is_file()
    # 重名拒绝
    assert client.post("/api/pxe-local/unattended-scripts",
                       json={"name": "rocky.ks", "content": "x"}).status_code == 409
    # 路径穿越拒绝
    assert client.post("/api/pxe-local/unattended-scripts",
                       json={"name": "../evil.ks", "content": "x"}).status_code == 400

    deleted = client.request("DELETE", "/api/pxe-local/unattended-scripts/rocky.ks")
    assert deleted.status_code == 200
    assert not (unattended / "rocky.ks").exists()
    assert client.request("DELETE",
                          "/api/pxe-local/unattended-scripts/nope.ks").status_code == 404


def test_delete_script_warns_when_referenced(client, unattended):
    """删掉被菜单条目引用的脚本：照删，但回 referenced_by 让前端提示。"""
    from xibmc.pxe_local import menu_template
    engine = menu_template.MenuTemplateEngine()
    engine.create({"name": "t", "entries": [
        {"label": "Ubuntu", "iso_id": 1, "answer_file": "centos.ks",
         "enabled": True, "order": 0}]})
    res = client.request("DELETE", "/api/pxe-local/unattended-scripts/centos.ks")
    assert res.status_code == 200
    assert res.json()["referenced_by"] == ["t"]
    assert not (unattended / "centos.ks").exists()


# ---------------------------------------------------------- 菜单↔ISO 对应

def _default_template(entries):
    from xibmc.pxe_local import menu_template
    engine = menu_template.MenuTemplateEngine()
    return engine.create({"name": "默认", "is_default": True, "entries": entries})


def test_menu_iso_map_healthy(client, monkeypatch, tmp_path):
    """10 个就绪 ISO ↔ 10 条条目：healthy=True。"""
    from xibmc.pxe_local import eiso as eiso_mod
    from xibmc.pxe_local import iso_catalog
    recs = [iso_catalog.ISORecord(id=i, filename=f"iso-{i}.iso",
                                  os_family="centos", version="",
                                  display_name=f"ISO {i}")
            for i in range(1, 11)]
    monkeypatch.setattr(iso_catalog.ISOCatalog, "list_isos", lambda self: recs)
    monkeypatch.setattr(iso_catalog.ISOCatalog, "ready_isos", lambda self: recs)
    # 磁盘上真有这些文件（核查会看 iso_dir/<filename> 在不在）
    iso_root = tmp_path / "isos"
    iso_root.mkdir()
    for i in range(1, 11):
        (iso_root / f"iso-{i}.iso").write_bytes(b"MZ" + bytes(1024))
    monkeypatch.setattr(eiso_mod, "iso_dir", lambda: iso_root)
    entries = [{"label": f"ISO {i}", "iso_id": i, "enabled": True, "order": i - 1}
               for i in range(1, 11)]
    _default_template(entries)

    res = client.get("/api/pxe-local/menu-iso-map")
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "template"
    assert body["summary"]["matched"] == 10
    assert body["summary"]["healthy"] is True
    assert body["orphan_entries"] == [] and body["uncovered_isos"] == []


def test_menu_iso_map_detects_both_orphan_kinds(client, monkeypatch, tmp_path):
    """双向孤儿：条目引用的 ISO 没了 + 就绪 ISO 没有条目。"""
    from xibmc.pxe_local import eiso as eiso_mod
    from xibmc.pxe_local import iso_catalog
    # 磁盘上只有 iso-1 / iso-2；iso-3 是陈尸记录（文件不在）
    iso_root = tmp_path / "isos"
    iso_root.mkdir()
    for n in ("iso-1.iso", "iso-2.iso"):
        (iso_root / n).write_bytes(b"MZ" + b"\0" * 1024)
    recs = [iso_catalog.ISORecord(id=1, filename="iso-1.iso", os_family="centos",
                                  version="", display_name="ISO 1"),
            iso_catalog.ISORecord(id=2, filename="iso-2.iso", os_family="centos",
                                  version="", display_name="ISO 2"),
            iso_catalog.ISORecord(id=3, filename="iso-3.iso", os_family="centos",
                                  version="", display_name="ISO 3（陈尸）")]
    monkeypatch.setattr(iso_catalog.ISOCatalog, "list_isos", lambda self: recs)
    monkeypatch.setattr(iso_catalog.ISOCatalog, "ready_isos", lambda self: recs)
    monkeypatch.setattr(eiso_mod, "iso_dir", lambda: iso_root)
    # 条目引用了不存在的 iso_id=99，且没给 iso-3 建条目
    _default_template([
        {"label": "ISO 1", "iso_id": 1, "enabled": True, "order": 0},
        {"label": "ghost", "iso_id": 99, "enabled": True, "order": 1},
        {"label": "no-script", "iso_id": 2, "answer_file": "nope.ks",
         "enabled": True, "order": 2},
    ])

    body = client.get("/api/pxe-local/menu-iso-map").json()
    s = body["summary"]
    assert s["healthy"] is False
    # 孤儿条目：iso_id=99 不存在 + iso-3 文件不在磁盘
    assert {o["ident"] for o in body["orphan_entries"]} == {"ghost"}
    # 未覆盖：iso-3 没有条目
    assert [u["id"] for u in body["uncovered_isos"]] == [3]
    # 缺脚本的条目单独标出（不算孤儿，但要让人看见）
    statuses = {e["ident"]: e["status"] for e in body["entries"]}
    assert statuses["no-script"] == "answer-missing"
