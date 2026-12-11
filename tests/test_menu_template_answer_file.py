"""菜单构建器：条目级无人值守脚本（answer_file）与实时预览的回归测试。

需求来源：启动菜单页的菜单构建器要能「把目录里可用的 ISO 关联成菜单条目，
并逐条配置无人值守脚本」。落在后端就是条目上多一个 ``answer_file``：
- 填了 → 渲染时优先用它（不再按 ISO 版本/家族猜）；
- 校验时要确认文件真的存在（否则菜单下发后客户端取 404）；
- 构建器实时预览 = 不落库渲染同一批条目。
"""

import json
import sys
import types
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.api.routes import local_pxe                        # noqa: E402
from xibmc.pxe_local import iso_catalog                       # noqa: E402
from xibmc.pxe_local import menu_template, service            # noqa: E402
from tests.iso_fakes import UBUNTU_SERVER, fake_index         # noqa: E402


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def unattended_root(tmp_path, monkeypatch):
    """无人值守目录：家族默认 + 版本化命名两份 user-data。"""
    root = tmp_path / "unattended"
    root.mkdir()
    (root / "user-data").write_text("#cloud-config\nfamily-default\n", encoding="utf-8")
    (root / "ubuntu-24.04-user-data").write_text("#cloud-config\nversioned\n",
                                                 encoding="utf-8")
    (root / "centos.ks").write_text("install\n", encoding="utf-8")
    (root / "meta-data").write_text("instance-id: iid-local01\n", encoding="utf-8")
    monkeypatch.setattr(service, "UNATTENDED_ROOT", root)
    monkeypatch.setitem(local_pxe._SERVE_ROOTS, "unattended", lambda: root)
    return root


ISO_NAME = "ubuntu-24.04-live-server-amd64.iso"


@pytest.fixture()
def iso_record(temp_db, iso_dir):
    """在临时库里登记一条就绪的 Ubuntu ISO，并在 ISO 目录里造一个真的微型 ISO。

    直启架构下菜单条目要打开 ISO 现场探测引导文件，只插库行不够——
    ``eiso`` 寻址不到文件时条目会退化成 "ISO not found"。
    """
    from tests.iso_builder import make_iso

    make_iso(iso_dir / ISO_NAME,
             {"/casper/vmlinuz": b"MZ" + b"K" * 200,
              "/casper/initrd": b"I" + b"N" * 80}, joliet=True)
    return storage.insert_pxe_iso({
        "filename": ISO_NAME,
        "display_name": "Ubuntu Server 24.04",
        "os_family": "ubuntu", "version": "24.04", "status": "ready",
        "size_bytes": 1, "boot_strategy": "cifs", "extracted_dir": "ubuntu",
    })


def _ubuntu_engine(fake_index, version: str = "24.04"):
    """带一条 Ubuntu ISO 记录的模板引擎。

    直启架构下条目要能打开 ISO 现场探测引导文件，因此用合成 ISO 索引；
    目录记录用 SimpleNamespace 顶替（``_build_entry_lines`` 只读属性）。
    """
    fake_index({ISO_NAME: UBUNTU_SERVER})
    rec = types.SimpleNamespace(
        id=20, status="ready", os_family="ubuntu", version=version,
        boot_strategy=iso_catalog.STRATEGY_CIFS,
        filename=ISO_NAME,
        image_key="ubuntu", extracted_dir="ubuntu",
    )
    engine = menu_template.MenuTemplateEngine()
    engine._catalog = types.SimpleNamespace(get=lambda iso_id: rec)  # noqa: SLF001
    return engine


def _entries(**over):
    base = {
        "ident": "install-ubuntu", "label": "Ubuntu Server 24.04",
        "iso_id": 20, "enabled": True, "order": 0,
    }
    base.update(over)
    return [base]


# ---------------------------------------------------------- answer_file 生效

def test_answer_file_overrides_auto_guess(unattended_root, fake_index):
    """条目显式选的脚本优先于自动猜测（这里是家族默认 user-data）。"""
    script = _ubuntu_engine(fake_index).render_entries(
        _entries(answer_file="user-data"), {}, "http://10.0.0.2:8787")
    assert "ds=nocloud-net;s=http://10.0.0.2:8787/pxe/unattended/user-data/" in script


def test_answer_file_empty_falls_back_to_guess(unattended_root, fake_index):
    """没填 answer_file 时保持原有行为：版本化命名优先。"""
    script = _ubuntu_engine(fake_index).render_entries(
        _entries(), {}, "http://10.0.0.2:8787")
    assert ("ds=nocloud-net;s=http://10.0.0.2:8787/pxe/unattended/"
            "ubuntu-24.04-user-data/") in script


def test_answer_file_survives_normalize(unattended_root):
    """保存→读取往返后 answer_file 不丢（老记录没有该字段时为空）。"""
    engine = menu_template.MenuTemplateEngine()
    normalized = engine._normalize_entries(  # noqa: SLF001
        _entries(answer_file="centos.ks"))
    assert normalized[0]["answer_file"] == "centos.ks"
    legacy = engine._normalize_entries([  # noqa: SLF001
        {"label": "old", "builtin": "local"}])[0]
    assert legacy["answer_file"] == ""


def test_validate_rejects_missing_answer_file(unattended_root):
    """脚本文件不存在必须在校验阶段报错，不能等客户端 404。"""
    engine = menu_template.MenuTemplateEngine()
    errors = engine.validate(_entries(answer_file="ghost-user-data"))
    assert any("ghost-user-data" in e for e in errors)
    assert engine.validate(_entries(answer_file="centos.ks")) == []


# ---------------------------------------------------------- 不落库渲染

def test_render_entries_matches_render_data(unattended_root, fake_index):
    """实时预览（render_entries）与保存后下发（render_data）内容一致。"""
    engine = _ubuntu_engine(fake_index)
    entries = _entries(answer_file="user-data")
    settings = {"menu-timeout": 5000, "default": "install-ubuntu"}

    live = engine.render_entries(entries, settings, "http://10.0.0.2:8787")
    saved = engine.render_data({
        "name": "t",
        "entries_json": json.dumps(entries, ensure_ascii=False),
        "global_settings_json": json.dumps(settings, ensure_ascii=False),
    }, "http://10.0.0.2:8787")
    # 只差模板名那行注释，其余必须逐行一致
    def strip_name(s: str) -> str:
        return "\n".join(
            l for l in s.splitlines() if not l.startswith("# x_ibmc PXE 菜单模板"))
    assert strip_name(live) == strip_name(saved)
    assert "set menu-timeout 5000" in live
    assert "set default install-ubuntu" in live


def test_render_entries_normalizes_idents(unattended_root, fake_index):
    """预览也要走 ident 生成与 order 排序，否则预览和下发对不上。"""
    script = _ubuntu_engine(fake_index).render_entries(
        [{"label": "Ubuntu Server 24.04", "iso_id": 20, "order": 1, "enabled": True},
         {"label": "Boot from local disk", "builtin": "local", "order": 0, "enabled": True}],
        {}, "http://10.0.0.2:8787")
    # ident 由标签生成（与 _slug 一致），不依赖调用方传
    assert ":ubuntu-server-24-04" in script
    assert ":local" in script


# ---------------------------------------------------------- 无人值守脚本读写接口

@pytest.fixture()
def isolated_transfer_monitor(monkeypatch):
    """文件分发会往进程级 TransferMonitor 记账，隔离它以免影响其它用例。"""
    import xibmc.pxe_local.transfer_monitor as tm
    fresh = tm.TransferMonitor()
    monkeypatch.setattr(tm, "monitor", lambda: fresh)
    return fresh


@pytest.fixture()
def client(temp_db, isolated_transfer_monitor):
    from fastapi.testclient import TestClient
    return TestClient(create_app())


def test_unattended_file_api_roundtrip(client, unattended_root):
    """构建器「编辑脚本」：读现有文件 → 改内容 → 写回。"""
    got = client.get("/api/pxe-local/unattended/user-data")
    assert got.status_code == 200
    assert got.json()["content"].startswith("#cloud-config")

    put = client.put("/api/pxe-local/unattended/user-data",
                     json={"content": "#cloud-config\nedited\n"})
    assert put.status_code == 200
    assert (unattended_root / "user-data").read_text(encoding="utf-8") == \
        "#cloud-config\nedited\n"


def test_unattended_file_api_creates_new(client, unattended_root):
    """新脚本文件名可以直接建（保存后即可被条目引用）。"""
    r = client.put("/api/pxe-local/unattended/rocky-9.ks",
                   json={"content": "install\n"})
    assert r.status_code == 200
    assert (unattended_root / "rocky-9.ks").is_file()


def test_unattended_file_api_rejects_bad_names(client, unattended_root):
    """带路径 / 点文件 / 不存在：一律拒绝，不暴露目录结构。"""
    assert client.put("/api/pxe-local/unattended/sub/dir.ks",
                      json={"content": "x"}).status_code == 400
    assert client.put("/api/pxe-local/unattended/.hidden",
                      json={"content": "x"}).status_code == 400
    assert client.get("/api/pxe-local/unattended/missing.ks").status_code == 404
    assert client.get(
        "/api/pxe-local/unattended/..%2F..%2Fconfig.py").status_code == 404


def test_written_script_is_served_as_nocloud_seed(client, unattended_root):
    """写进去的脚本立刻能当 NoCloud 种子目录用（/user-data + /meta-data）。"""
    client.put("/api/pxe-local/unattended/rocky-9.ks", json={"content": "install\n"})
    assert client.get("/pxe/unattended/rocky-9.ks/user-data").status_code == 200
    assert client.get("/pxe/unattended/rocky-9.ks/meta-data").status_code == 200


# ---------------------------------------------------------- 模板 API 输出

def test_template_api_returns_parsed_entries(client, unattended_root):
    """模板详情必须带解析后的 entries / global_settings（构建器编辑用）。"""
    created = client.post("/api/pxe-local/templates", json={
        "name": "构建器菜单",
        "is_default": True,
        "entries": _entries(answer_file="user-data"),
        "global_settings": {"menu-timeout": 15000, "default": "install-ubuntu"},
    }).json()
    tpl_id = created["id"]

    got = client.get(f"/api/pxe-local/templates/{tpl_id}").json()
    assert got["entries"][0]["answer_file"] == "user-data"
    assert got["global_settings"]["menu-timeout"] == 15000
    # 原始 JSON 字段仍在（render_data 用它）
    assert isinstance(got["entries_json"], str)

    listed = client.get("/api/pxe-local/templates").json()["items"]
    assert any(t["id"] == tpl_id and t["entries"] for t in listed)


# ---------------------------------------------------------- 条目绑定装机方案

def _make_plan(name: str) -> int:
    from xibmc.pxe_local import install_plans
    return install_plans.save_plan({
        "name": name,
        "os_type": "ubuntu",
        "version": "24.04",
        "partition_plan": {"method": "automatic"},
        "network": {"dhcp": True},
    })["id"]


def test_entry_model_is_iso_only(temp_db, unattended_root, iso_record):
    """条目只与 ISO 关联：规范化后不产生 image_key / plan_id 字段。"""
    engine = menu_template.MenuTemplateEngine()
    entry = engine._normalize_entries(  # noqa: SLF001
        _entries(answer_file="user-data", iso_id=iso_record))[0]
    assert "plan_id" not in entry
    assert "image_key" not in entry
    assert entry["iso_id"] == iso_record
    assert entry["answer_file"] == "user-data"
    # 传入旧字段也被剥掉（库里历史条目同步时收敛）
    legacy = engine._normalize_entries(  # noqa: SLF001
        _entries(plan_id=5, image_key="ubuntu", iso_id=iso_record))[0]
    assert "plan_id" not in legacy and "image_key" not in legacy


def test_validate_rejects_missing_answer_file(temp_db, unattended_root, iso_record):
    """显式选的无人值守脚本不存在时，校验阶段必须报错（客户端会 404）。"""
    engine = menu_template.MenuTemplateEngine()
    errors = engine.validate(_entries(answer_file="nope.ks", iso_id=iso_record))
    assert any("nope.ks" in e for e in errors)
    assert engine.validate(_entries(answer_file="user-data",
                                    iso_id=iso_record)) == []


def test_duplicate_plan_name_is_rejected(temp_db, unattended_root):
    """方案名在库里唯一：重名要给可读错误，而不是 IntegrityError 500。"""
    from xibmc.pxe_local import install_plans
    _make_plan("重名方案")
    with pytest.raises(ValueError, match="已存在"):
        install_plans.save_plan({"name": "重名方案", "os_type": "ubuntu"})


def test_plan_script_roundtrip_via_api(client, unattended_root, iso_record):
    """选方案 → 渲染成无人值守脚本 → 菜单条目引用它（构建器的落地链路）。"""
    plan_id = _make_plan("api-plan")

    saved = client.post("/api/pxe-local/install-script/save",
                        json={"plan_id": plan_id, "iso_id": iso_record})
    assert saved.status_code == 200
    filename = saved.json()["filename"]
    assert (unattended_root / filename).is_file()

    # 渲染出的菜单引用该文件，且 NoCloud 种子可达
    preview = client.post("/api/pxe-local/templates/preview", json={
        "entries": _entries(iso_id=iso_record, answer_file=filename),
        "global_settings": {},
    }).json()["menu"]
    assert f"/pxe/unattended/{filename}/" in preview
    assert client.get(f"/pxe/unattended/{filename}/user-data").status_code == 200
    assert client.get(f"/pxe/unattended/{filename}/meta-data").status_code == 200


def test_preview_entries_endpoint(client, unattended_root, iso_record):
    """POST /templates/preview：不落库也能拿到渲染结果。"""
    before = client.get("/api/pxe-local/templates").json()["count"]
    r = client.post("/api/pxe-local/templates/preview", json={
        "entries": _entries(iso_id=iso_record, answer_file="user-data"),
        "global_settings": {"menu-timeout": 5000},
    })
    assert r.status_code == 200
    assert "ds=nocloud-net;s=http://" in r.json()["menu"]
    assert "/pxe/unattended/user-data/" in r.json()["menu"]
    # 预览不落库
    assert client.get("/api/pxe-local/templates").json()["count"] == before
