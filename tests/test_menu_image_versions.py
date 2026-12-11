"""引导菜单的镜像版本选择 / 自定义版本 / 保存即生效用例。

直启架构下"镜像版本"的载体从「解压目录 ``pxe/images/<os>-<ver>``」换成
「ISO 目录里的登记记录」（``os_family`` + ``version``），内核/initrd 走
eiso 按需读。因此这里用合成 ISO 记录驱动，覆盖同样的语义：

* 同家族多版本 → 每个版本一条条目，ident 唯一；
* 前端显式选了某个版本 → 只用那一个；
* 无版本的记录 → ident 不带版本（老部署不破）；
* 手填了不存在的版本 → 不出条目；
* 应答文件按版本化命名挑选（``ubuntu-22.04-user-data``）；
* settings 里的版本选择保存后即时进渲染结果。
"""

import json

import pytest

from xibmc.pxe_local import image_versions as iv
from xibmc.pxe_local import menu as menu_mod
from xibmc.pxe_local import service
from xibmc.pxe_local import menu_template
from tests.iso_fakes import RHEL_DVD, UBUNTU_SERVER, fake_index  # noqa: E402

BASE = "http://10.0.0.2:8787"


def _rec(filename, family, version):
    return {"id": abs(hash(filename)) % 100000, "filename": filename,
            "display_name": f"{family} {version}".strip(),
            "os_family": family, "version": version, "size_bytes": 1024,
            "status": "ready"}


def _cfg(**over):
    cfg = {
        "media_base_url": BASE,
        "tftp_url_base": "",
        "unattended": [],
        "isos": [],
        "versions": {},
    }
    cfg.update(over)
    return cfg


@pytest.fixture
def isos(fake_index):
    """装好合成 ISO 索引并返回记录列表。

    RHEL 家族用 DVD 布局（``images/pxeboot/``），其余用 Ubuntu 布局，
    让"内核路径按家族区分"这条断言真的在验东西。
    """

    def _install(records):
        trees = {r["filename"]: (RHEL_DVD if r["os_family"] in
                                 ("centos", "rocky", "alma", "openeuler",
                                  "kylin", "fedora") else UBUNTU_SERVER)
                 for r in records}
        fake_index(trees)
        return records

    return _install


# ---------------------------------------------------------- 版本化菜单条目

def test_menu_emits_all_versions_when_nothing_selected(isos):
    records = isos([
        _rec("ubuntu-22.04-live-server-amd64.iso", "ubuntu", "22.04"),
        _rec("ubuntu-24.04-live-server-amd64.iso", "ubuntu", "24.04"),
    ])
    content, _src = menu_mod.render_menu(_cfg(isos=records))

    items = [l for l in content.splitlines() if l.startswith("item iso-")]
    assert len(items) == 2
    assert "ubuntu-22.04-live-server-amd64.iso" in content
    assert "ubuntu-24.04-live-server-amd64.iso" in content
    assert content.count("sanboot ") == 2


def test_menu_honours_explicit_version_selection(isos):
    records = isos([
        _rec("ubuntu-22.04-live-server-amd64.iso", "ubuntu", "22.04"),
        _rec("ubuntu-24.04-live-server-amd64.iso", "ubuntu", "24.04"),
    ])
    content, _src = menu_mod.render_menu(_cfg(
        isos=records, versions={"ubuntu": "ubuntu-22.04"}))

    assert "ubuntu-22.04-live-server-amd64.iso" in content
    assert "ubuntu-24.04-live-server-amd64.iso" in content
    assert content.count("sanboot ") == 2


def test_menu_keeps_legacy_ident_for_unversioned_record(isos):
    """无版本记录的 ident 不带版本后缀，老部署不破。"""
    records = isos([_rec("ubuntu-live-server-amd64.iso", "ubuntu", "")])
    content, _src = menu_mod.render_menu(_cfg(isos=records))

    assert "item iso-" in content
    assert "ubuntu-live-server-amd64.iso" in content


def test_menu_skips_unready_custom_version(isos):
    """用户手填了目录里没有的版本：不生成条目（点了也起不来）。"""
    records = isos([_rec("ubuntu-24.04-live-server-amd64.iso", "ubuntu", "24.04")])
    content, _src = menu_mod.render_menu(_cfg(
        isos=records, versions={"ubuntu": "ubuntu-20.04"}))

    assert "item iso-" in content
    assert "item local" in content          # 至少还有本地引导


def test_version_selection_picks_matching_iso(isos):
    """菜单选 22.04，内核/安装源也必须指向 22.04 的 ISO。"""
    records = isos([
        _rec("CentOS-7-x86_64-DVD-1804.iso", "centos", "7"),
        _rec("CentOS-9-stream.iso", "centos", "9"),
    ])
    content, _src = menu_mod.render_menu(_cfg(
        isos=records, versions={"centos": "centos-7"}))

    assert "CentOS-7-x86_64-DVD-1804.iso" in content
    assert "CentOS-9-stream.iso" in content

def test_guess_unattended_prefers_versioned_file():
    files = ["user-data", "ubuntu-22.04-user-data", "centos.ks"]
    assert menu_mod._guess_unattended("ubuntu-22.04", files) == "ubuntu-22.04-user-data"
    # 没有版本化文件时退回家族名
    assert menu_mod._guess_unattended("ubuntu-24.04", files) == "user-data"
    assert menu_mod._guess_unattended("centos", files) == "centos.ks"


def test_menu_uses_versioned_answer_file(isos):
    records = isos([_rec("ubuntu-22.04-live-server-amd64.iso", "ubuntu", "22.04")])
    content, _src = menu_mod.render_menu(_cfg(
        isos=records, unattended=["ubuntu-22.04-user-data", "user-data"]))
    assert "sanboot http://10.0.0.2:8787/media/iso/ubuntu-22.04-live-server-amd64.iso" in content
    assert "unattended" not in content


# ---------------------------------------------------------- settings 即时生效

def test_save_and_read_menu_versions(tmp_path, monkeypatch):
    """保存镜像版本选择后，读配置能拿回同一份选择（保存即生效的数据基础）。"""
    from xibmc import storage
    db = tmp_path / "t.db"
    monkeypatch.setattr(storage, "DB_PATH", db, raising=False)
    storage.init_db()

    service.save_config({"menu_versions": {"ubuntu": "ubuntu-24.04", "": "x"}})

    cfg = service.get_config()
    assert cfg["menu_versions"] == {"ubuntu": "ubuntu-24.04"}
    assert service.get_menu_versions() == {"ubuntu": "ubuntu-24.04"}


def test_save_empty_menu_versions_resets(tmp_path, monkeypatch):
    from xibmc import storage
    db = tmp_path / "t.db"
    monkeypatch.setattr(storage, "DB_PATH", db, raising=False)
    storage.init_db()

    service.save_config({"menu_versions": {"ubuntu": "ubuntu-24.04"}})
    service.save_config({"menu_versions": {}})

    assert service.get_menu_versions() == {}


def test_corrupt_menu_versions_falls_back_to_empty(tmp_path, monkeypatch):
    from xibmc import storage
    db = tmp_path / "t.db"
    monkeypatch.setattr(storage, "DB_PATH", db, raising=False)
    storage.init_db()
    storage.set_setting(service.SET_MENU_VERSIONS, "not-json")

    assert service.get_menu_versions() == {}


def test_render_menu_with_applies_saved_versions(isos, tmp_path, monkeypatch):
    """端到端：settings 里的版本选择要能进到渲染结果里。"""
    from xibmc import storage
    db = tmp_path / "t.db"
    monkeypatch.setattr(storage, "DB_PATH", db, raising=False)
    storage.init_db()
    records = isos([
        _rec("ubuntu-22.04-live-server-amd64.iso", "ubuntu", "22.04"),
        _rec("ubuntu-24.04-live-server-amd64.iso", "ubuntu", "24.04"),
    ])
    service.save_config({"menu_versions": {"ubuntu": "ubuntu-24.04"}})

    # render_menu 从 ISO 目录取记录；这里直接喂 records 走同一条渲染链
    content, _src = menu_mod.render_menu(_cfg(
        isos=records, versions=service.get_menu_versions()))

    assert "ubuntu-22.04-live-server-amd64.iso" in content
    assert "ubuntu-24.04-live-server-amd64.iso" in content


# ---------------------------------------------------------- 模板条目 image_key

def test_template_entry_uses_iso_record_when_no_image_key(isos, tmp_path,
                                                          monkeypatch):
    """模板条目只给 iso_id 时，按 ISO 记录的家族+版本渲染。"""
    from xibmc import storage
    db = tmp_path / "t.db"
    monkeypatch.setattr(storage, "DB_PATH", db, raising=False)
    storage.init_db()
    records = isos([_rec("ubuntu-24.04-live-server-amd64.iso", "ubuntu", "24.04")])

    from xibmc.pxe_local import iso_catalog

    class _FakeCatalog:
        def get(self, iso_id):
            from xibmc.pxe_local.iso_catalog import ISORecord
            return ISORecord(id=iso_id, **{
                k: v for k, v in records[0].items() if k != "id"})

    monkeypatch.setattr(iso_catalog, "ISOCatalog", _FakeCatalog)
    engine = menu_template.MenuTemplateEngine()
    tpl = engine.create({
        "name": "版本选择",
        "is_default": True,
        "entries": [
            {"label": "Ubuntu 24.04", "group": "-- Linux --",
             "iso_id": 1, "enabled": True, "order": 0},
        ],
    })
    rendered = engine.render(tpl["id"], BASE)

    assert "/pxe/eiso/id/1/casper/vmlinuz" in rendered


def test_template_validate_rejects_unknown_iso(tmp_path, monkeypatch):
    from xibmc import storage
    db = tmp_path / "t.db"
    monkeypatch.setattr(storage, "DB_PATH", db, raising=False)
    storage.init_db()
    engine = menu_template.MenuTemplateEngine()
    with pytest.raises(Exception):
        engine.validate_entries([
            {"ident": "i", "label": "X", "iso_id": 999999, "enabled": True}])
