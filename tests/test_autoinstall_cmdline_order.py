"""Ubuntu autoinstall 内核参数相对 `---` 位置的回归测试。

casper 约定：`---` **之后**的参数会被抄进装机后系统的 bootloader（官方 ISO 的
``linux /casper/vmlinuz --- quiet splash`` 即此用法——quiet splash 是带给装机后
系统的）。安装器自己的参数（``autoinstall`` / ``ds=nocloud-net``）必须放在
`---` 之前，否则：

1. subiquity 不把 ``autoinstall`` 当作内核命令行参数，装到 configure_apt 时弹
   "Confirmation is required to continue / Add 'autoinstall' to your kernel
   command line to avoid this"，无人值守断在那里等人回答 yes/no；
2. 这两个参数会被写进装机后系统的 GRUB_CMDLINE，装好的机器每次开机都去拉一遍
   user-data。

cloud-init 读的是原始 /proc/cmdline，所以放错位置时 user-data 照样能拉到、
autoinstall 段也照跑，只是 subiquity 不认账——现场只看到确认框，很难查。

Ubuntu 的 url= 档内核行走同一处拼装，
因此这里对两条路都钉住。
"""

import re
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.pxe_local import menu  # noqa: E402
from tests.iso_fakes import (UBUNTU_DESKTOP, UBUNTU_SERVER,  # noqa: E402
                             fake_index)

SERVER_ISO = "ubuntu-24.04-live-server-amd64.iso"
DESKTOP_ISO = "ubuntu-24.04-desktop-amd64.iso"
BASE = "http://192.168.142.1:8787"


def _kernel_line(script: str, ident: str) -> str:
    lines = script.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.strip() == f":{ident}")
    for ln in lines[start + 1:]:
        if ln.startswith(":"):
            break
        if ln.startswith("kernel "):
            return ln
    raise AssertionError(f"{ident} 条目里没有 kernel 行")


def _assert_autoinstall_before_separator(line: str) -> None:
    """autoinstall / ds=nocloud-net 都必须在 `---` 之前，`---` 收尾。"""
    assert "autoinstall" in line, line
    assert "ds=nocloud-net;s=" in line, line
    assert " ---" in line, line
    assert line.index("autoinstall") < line.index(" ---"), line
    assert line.index("ds=nocloud-net") < line.index(" ---"), line
    # `---` 之后不能再有内核参数：那些会被抄进装机后系统的 bootloader。
    # 允许的只有 iPXE 命令链（`||` / `&&` 后面挂的是 echo 内存提示）。
    tail = re.split(r"\|\||&&", line.split(" ---", 1)[1], maxsplit=1)[0]
    assert tail.strip() == "", line


def _menu(isos, unattended_files=(), **kw):
    records = [{
        "id": index, "filename": name, "display_name": Path(name).stem,
        "os_family": "ubuntu-desktop" if "desktop" in name else "ubuntu",
        "version": "24.04", "size_bytes": 1024, "status": "ready",
    } for index, name in enumerate(isos, 1)]
    return menu.default_menu(media_base_url=BASE, isos=records,
                             unattended=list(unattended_files), **kw)


# ------------------------- 两条安装源链路 -------------------------

def test_url_entry_puts_autoinstall_before_separator(fake_index):
    fake_index({SERVER_ISO: UBUNTU_SERVER})
    script = _menu([SERVER_ISO], ["ubuntu-24.04-user-data"])
    _assert_autoinstall_before_separator(
        _kernel_line(script, "install-ubuntu-24.04"))


def test_url_entry_puts_autoinstall_before_separator(fake_index, monkeypatch):
    """切到 url= 档（整块 ISO 进内存）时位置要求相同。"""
    fake_index({SERVER_ISO: UBUNTU_SERVER})
    script = _menu([SERVER_ISO], ["ubuntu-24.04-user-data"])
    line = _kernel_line(script, "install-ubuntu-24.04")
    _assert_autoinstall_before_separator(line)
    # url= 档：整块 ISO 进 tmpfs，ramdisk_size 必须装得下它（按 ISO 大小算）
    assert f"root=/dev/ram0 ramdisk_size=" in line
    assert f"url={BASE}/pxe/riso/id/1.iso" in line


def test_desktop_entry_puts_autoinstall_before_separator(fake_index):
    fake_index({SERVER_ISO: UBUNTU_SERVER, DESKTOP_ISO: UBUNTU_DESKTOP})
    script = _menu([SERVER_ISO, DESKTOP_ISO], ["ubuntu-desktop-24.04-user-data"])
    _assert_autoinstall_before_separator(
        _kernel_line(script, "install-ubuntu-desktop-24.04"))


def test_entry_without_answer_file_still_has_autoinstall_before_separator(fake_index):
    fake_index({SERVER_ISO: UBUNTU_SERVER})
    script = _menu([SERVER_ISO], [])
    line = _kernel_line(script, "install-ubuntu-24.04")
    assert "autoinstall" in line
    assert line.index("autoinstall") < line.index(" ---"), line
    assert "ds=nocloud-net" not in line


# ------------------------- 模板渲染路径 -------------------------

def test_menu_template_puts_autoinstall_before_separator(fake_index, monkeypatch):
    """menu_template 是与 default_menu 并行的第二条渲染路径，同样会拼
    ds=nocloud-net，必须一起钉住。"""
    from xibmc.pxe_local import iso_catalog, menu_template

    fake_index({SERVER_ISO: UBUNTU_SERVER})

    class _FakeCatalog:
        def get(self, iso_id):
            return iso_catalog.ISORecord(
                id=iso_id, filename=SERVER_ISO, display_name="Ubuntu Server",
                os_family="ubuntu", version="24.04", status="ready")

    monkeypatch.setattr(menu_template, "iso_catalog",
                        type("m", (), {"ISOCatalog": _FakeCatalog,
                                       "_FAMILY_ALIASES":
                                       iso_catalog._FAMILY_ALIASES}))
    engine = menu_template.MenuTemplateEngine()
    # iso_id 指向合成索引里的 1 号 ISO
    tpl = {
        "name": "t",
        "entries_json": '[{"ident":"i","label":"Ubuntu Server","iso_id":1,'
                        '"answer_file":"ubuntu-24.04-user-data",'
                        '"enabled":true,"order":0}]',
        "global_settings_json": "{}",
    }
    script = engine.render_data(tpl, BASE)
    _assert_autoinstall_before_separator(
        next(ln for ln in script.splitlines() if ln.startswith("kernel ")))
