"""引导菜单：交互式安装条目 + 自动安装配置接通的回归测试。

需求来源（2026-11-13 现场，直启重构后仍然要成立）：
1. 启动菜单里每个系统都要有**自己的安装页面**（manual 条目）——内核与
   安装源完全一致，只去掉应答文件参数；
2. 无人值守条目的安装源必须真的可用：RHEL 系 ``inst.repo`` 指向 eiso
   （ISO 内部目录，anaconda 按需读 Packages/repodata），不再是只有
   vmlinuz/initrd 的 ``pxe/images/<key>``；
3. Ubuntu 条目要带 casper 认的参数（``cloud-config-url=/dev/null`` +
   ``url=`` 或 ``iso-scan/filename=``）；
4. 家族判定不能错：``ubuntu-desktop`` 走 autoinstall、``kylin`` 走 kickstart；
5. GRUB 菜单的 base_url 必须取 **PXE 监听网卡**，不能是 import 期猜的
   ``config.HOST``。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.pxe_local import iso_catalog             # noqa: E402
from xibmc.pxe_local import menu_template  # noqa: E402
from xibmc.pxe_local import service  # noqa: E402
from tests.iso_fakes import (DEBIAN_NETINST, ESXI, RHEL_DVD,  # noqa: E402
                             SUSE_DVD, UBUNTU_DESKTOP, UBUNTU_SERVER,
                             WINDOWS, fake_index)

BASE = "http://192.168.142.1:8787"

_UBUNTU_SERVER_ISO = "ubuntu-24.04-live-server-amd64.iso"
_UBUNTU_DESKTOP_ISO = "ubuntu-24.04-desktop-amd64.iso"
_ALMA_ISO = "AlmaLinux-9-latest-x86_64-minimal.iso"
_KYLIN_ISO = "Kylin-Server-V10-SP3-20240426-X86_64.iso"
_ESXI_ISO = "ESXi-7.0U3m.iso"
_WINDOWS_ISO = "cn_windows_10.iso"

_TREES = {
    _UBUNTU_SERVER_ISO: UBUNTU_SERVER,
    _UBUNTU_DESKTOP_ISO: UBUNTU_DESKTOP,
    _ALMA_ISO: RHEL_DVD,
    _KYLIN_ISO: RHEL_DVD,
    _ESXI_ISO: ESXI,
    _WINDOWS_ISO: WINDOWS,
}

_FAMILY = {
    _UBUNTU_SERVER_ISO: ("ubuntu", "24.04"),
    _UBUNTU_DESKTOP_ISO: ("ubuntu-desktop", "24.04"),
    _ALMA_ISO: ("alma", "9"),
    _KYLIN_ISO: ("kylin", "10"),
    _ESXI_ISO: ("esxi", "7.0"),
    _WINDOWS_ISO: ("windows", "10"),
}


class _Rec:
    """ISOCatalog 记录的轻量替身（menu 只用属性访问）。"""

    def __init__(self, *, filename, os_family, version="", display_name="",
                 boot_strategy=""):
        self.id = 1
        self.filename = filename
        self.os_family = os_family
        self.version = version
        self.extracted_dir = ""
        self.display_name = display_name or os_family
        self.boot_strategy = boot_strategy
        self.status = "ready"
        self.dist = None


def _records(names):
    return [_Rec(filename=n, os_family=_FAMILY[n][0], version=_FAMILY[n][1])
            for n in names]


def _install(fake_index, names=None):
    """装好合成 ISO 索引，并让 ISOCatalog 返回对应的假记录。

    打在**真模块对象**的 ``ISOCatalog`` 属性上：被测函数内部是
    ``from . import iso_catalog`` 之后再用 ``iso_catalog.ISOCatalog()``，
    替换模块级名字才能生效。
    """
    trees = {n: _TREES[n] for n in (names or list(_TREES))}
    fake_index(trees)

    class _FakeCatalog:
        def list_isos(self):
            return _records(list(trees))

        def get(self, iso_id):
            recs = _records(list(trees))
            return recs[iso_id - 1] if 0 < iso_id <= len(recs) else None

    _patch_catalog(_FakeCatalog)
    return trees


def _patch_catalog(cls):
    """把 iso_catalog.ISOCatalog 换成 cls。

    还原由本模块的 autouse 夹具 ``_restore_catalog`` 负责：直接改模块
    属性后若不还原，替身会泄漏到同进程后续所有用例（例如 test_imagelib
    要用的 register_iso / register_downloaded / get_by_filename 就会
    变成 AttributeError）。
    """
    iso_catalog.ISOCatalog = cls
    return cls


@pytest.fixture(autouse=True)
def _restore_catalog():
    """用例结束后还原 iso_catalog.ISOCatalog，防止替身跨文件泄漏。"""
    original = iso_catalog.ISOCatalog
    yield
    iso_catalog.ISOCatalog = original
# -------------------------------------------- iPXE 模板菜单（另一条生效链路）

def _engine_tpl(entries):
    import json
    return {"name": "t", "entries_json": json.dumps(entries),
            "global_settings_json": "{}"}


def test_ipxe_template_emits_manual_twin(fake_index):
    _install(fake_index, [_UBUNTU_SERVER_ISO])
    script = menu_template.MenuTemplateEngine().render_data(
        _engine_tpl([{"ident": "i", "label": "Ubuntu Server", "iso_id": 1,
                      "enabled": True, "order": 0}]), BASE)
    assert ":i" in script and ":i-manual" in script
    assert "kernel " in script


def test_ipxe_template_manual_twin_can_be_disabled(fake_index):
    _install(fake_index, [_UBUNTU_SERVER_ISO])
    tpl = _engine_tpl([{"ident": "i", "label": "Ubuntu Server", "iso_id": 1,
                        "enabled": True, "order": 0}])
    tpl["global_settings_json"] = '{"interactive": false}'
    script = menu_template.MenuTemplateEngine().render_data(tpl, BASE)
    assert ":i-manual" not in script


def test_ipxe_template_manual_entry_rejects_answer_file(fake_index):
    _install(fake_index, [_UBUNTU_SERVER_ISO])
    script = menu_template.MenuTemplateEngine().render_data(
        _engine_tpl([{"ident": "i", "label": "Ubuntu Server", "iso_id": 1,
                      "enabled": True, "order": 0,
                      "answer_file": "ubuntu-24.04-user-data"}]), BASE)
    manual = script.split(":i-manual", 1)[1]
    assert "ds=nocloud-net" not in manual

