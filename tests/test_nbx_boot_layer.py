"""netboot.xyz 引导层回归：变量、ISO 探测、各家族引导行、菜单渲染、单机绑定。

覆盖 2026-11-17 的「去掉 iVentoy、改用 netboot.xyz」重构必须成立的行为：

1. ``$$NBX_*$$`` 变量按客户端展开；存量 ``$$VT_*$$`` 名字迁移后等价可用；
2. Ubuntu 走 ``url=`` 档（stock iPXE 可跑，不依赖改版 ROM 的 HTTP 块设备）；
3. RHEL 系 ``inst.repo`` 指向 eiso 根；Debian preseed；SUSE autoyast；
4. 无内核/initrd 的介质不再整块 sanboot（必烂屏），改为可读提示；
5. netboot.xyz 风格菜单：架构探测、层级菜单、``:xxx_exit`` 退出链、
   ``:menu`` 别名、ASCII 菜单文本；
6. 单机（MAC）绑定：不出菜单，直接进该条目的引导行。
"""

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.pxe_local import nbx, nbx_menu                      # noqa: E402
from tests.iso_fakes import UBUNTU_SERVER, fake_index         # noqa: E402

BASE = "http://10.0.0.2:8787"
UA = f"{BASE}/pxe/unattended"

PROBE_UBUNTU = {"kernel": "/casper/vmlinuz", "initrd": "/casper/initrd"}
PROBE_RHEL = {"kernel": "/images/pxeboot/vmlinuz",
              "initrd": "/images/pxeboot/initrd.img", "repo_ready": True}
PROBE_EMPTY: dict = {}


def _entry(**kw):
    base = {"ident": "install-x", "label": "X", "iso_id": "1",
            "iso_pmd5": "0" * 32, "iso_name": "x.iso", "os_family": "",
            "iso_size": 2 * 1024 ** 3}
    base.update(kw)
    return base


def _boot(entry, probe):
    boot = nbx.BootEntry(
        ident=entry["ident"], label=entry["label"], iso_id=entry["iso_id"],
        iso_pmd5=entry["iso_pmd5"], iso_name=entry["iso_name"],
        os_family=entry.get("os_family", ""),
        answer_file=entry.get("answer_file", ""),
        manual=entry.get("manual", False),
        extra_args=entry.get("extra_args", ""),
        iso_size=entry.get("iso_size", 0))
    probe_obj = nbx.IsoProbe(
        kernel=probe.get("kernel", ""), initrd=probe.get("initrd", ""),
        windows=dict(probe.get("windows") or {}),
        esxi=dict(probe.get("esxi") or {}),
        repo_ready=bool(probe.get("repo_ready")))
    return "\n".join(nbx.boot_lines(BASE, UA, boot, probe_obj))


# ------------------------- 变量 -------------------------

def test_nbx_variables_expand_per_client():
    ctx = nbx.NbxContext(mac="AA-BB-CC-DD-EE-FF", client_ip="10.0.0.55",
                         server_ip="10.0.0.2", net_mask="255.255.255.0",
                         gateway="10.0.0.1", dns="10.0.0.1", http_port="8787")
    values = ctx.values()
    assert values["NBX_CLIENT_MAC_COLON_LOWER"] == "aa:bb:cc:dd:ee:ff"
    assert values["NBX_CLIENT_MAC_COLON_UPPER"] == "AA:BB:CC:DD:EE:FF"
    assert values["NBX_CLIENT_MAC_DASH_LOWER"] == "aa-bb-cc-dd-ee-ff"
    assert values["NBX_NET_MASK_LEN"] == "24"
    assert values["NBX_HTTP_URL"] == "http://10.0.0.2:8787"
    text = ("mac=$$NBX_CLIENT_MAC_COLON_LOWER$$ ip=$$NBX_CLIENT_IP$$ "
            "gw=$$NBX_GATEWAY$$")
    out = nbx.expand_variables(text, ctx)
    assert "mac=aa:bb:cc:dd:ee:ff" in out
    assert "ip=10.0.0.55" in out
    assert "gw=10.0.0.1" in out
    assert "$$NBX_" not in out


def test_unknown_nbx_variable_is_kept_verbatim():
    ctx = nbx.NbxContext(mac="aa-bb-cc-dd-ee-ff")
    out = nbx.expand_variables("x $$NBX_NOT_A_VAR$$ y", ctx)
    assert "$$NBX_NOT_A_VAR$$" in out


def test_vt_variables_migrate_to_nbx_names():
    migrated = nbx.migrate_vt_variables(
        "mac=$$VT_MAC_COLON_LOWER$$ gw=$$VT_GATEWAY$$ mask=$$VT_NET_MASK$$")
    assert "$$NBX_CLIENT_MAC_COLON_LOWER$$" in migrated
    assert "$$NBX_GATEWAY$$" in migrated
    assert "$$NBX_NET_MASK$$" in migrated
    assert "$$VT_" not in migrated


def test_vt_to_nbx_map_covers_documented_names():
    for name in ("VT_MAC_COLON_LOWER", "VT_SERVER_IP", "VT_LOCAL_IP",
                 "VT_NET_MASK", "VT_GATEWAY", "VT_HTTP_PORT",
                 "VT_IMG_ID", "VT_IMG_PMD5", "VT_IMG_PMD5_HTTP_URL"):
        assert name in nbx.VT_TO_NBX


# ------------------------- 各家族引导行 -------------------------

def test_ubuntu_uses_url_mode_on_stock_ipxe(fake_index):
    """Ubuntu：kernel/initrd 走 eiso + url= 整块进内存，不依赖改版 ROM。"""
    fake_index({"ubuntu-24.04.iso": UBUNTU_SERVER})
    block = _boot(_entry(os_family="ubuntu", iso_id="1",
                         answer_file="ubuntu-24.04-user-data",
                         iso_size=3 * 1024 ** 3), PROBE_UBUNTU)
    assert "sanhook" not in block
    assert "root=/dev/ram0 ramdisk_size=" in block
    assert f"url={BASE}/pxe/riso/id/1.iso" in block
    assert "ip=dhcp autoinstall" in block
    assert "cloud-config-url=/dev/null" in block
    assert f"ds=nocloud-net;s={UA}/ubuntu-24.04-user-data/" in block
    assert f"kernel {BASE}/pxe/eiso/id/1/casper/vmlinuz" in block
    assert f"initrd {BASE}/pxe/eiso/id/1/casper/initrd" in block


def test_ubuntu_manual_entry_keeps_same_source(fake_index):
    fake_index({"ubuntu-24.04.iso": UBUNTU_SERVER})
    block = _boot(_entry(os_family="ubuntu", iso_id="1", manual=True,
                         iso_size=3 * 1024 ** 3), PROBE_UBUNTU)
    assert "autoinstall" not in block
    assert "ds=nocloud-net" not in block
    assert f"url={BASE}/pxe/riso/id/1.iso" in block


def test_rhel_family_points_inst_repo_at_eiso(fake_index):
    fake_index({"rocky-9.4.iso": {}})
    block = _boot(_entry(os_family="rocky", iso_id="1",
                         answer_file="rocky.ks"), PROBE_RHEL)
    assert f"ip=dhcp inst.repo={BASE}/pxe/eiso/id/1/" in block
    assert f"inst.ks={UA}/rocky.ks inst.ks.sendmac inst.ks.sendsn" in block
    assert f"initrd {BASE}/pxe/eiso/id/1/images/pxeboot/initrd.img" in block


def test_debian_uses_preseed(fake_index):
    fake_index({"debian-12.iso": {}})
    block = _boot(_entry(os_family="debian", iso_id="1",
                         answer_file="preseed.cfg"),
                  {"kernel": "/install.amd/vmlinuz",
                   "initrd": "/install.amd/initrd.gz"})
    assert "auto=true priority=critical ip=dhcp" in block
    assert f"auto url={UA}/preseed.cfg" in block


def test_suse_uses_autoyast(fake_index):
    fake_index({"opensuse-15.iso": {}})
    block = _boot(_entry(os_family="opensuse", iso_id="1",
                         answer_file="autoinst.xml"),
                  {"kernel": "/boot/x86_64/loader/linux",
                   "initrd": "/boot/x86_64/loader/initrd"})
    assert f"autoyast={UA}/autoinst.xml" in block


def test_iso_without_kernel_gets_hint_not_sanboot(fake_index):
    """工具盘：不再整块 sanboot（stock iPXE 必烂屏），给可读提示。"""
    fake_index({"systemrescue.iso": {}})
    block = _boot(_entry(os_family="tool", iso_id="1"), PROBE_EMPTY)
    assert "sanboot" not in block
    assert "no kernel/initrd inside this ISO" in block
    assert "upstream netboot.xyz" in block
    assert "goto menu" in block          # :menu 别名在两种菜单形态里都存在


# ------------------------- netboot.xyz 风格菜单 -------------------------

ENTRIES = [
    _entry(ident="install-ubuntu-24.04", label="Ubuntu Server 24.04",
           os_family="ubuntu", answer_file="ubuntu-24.04-user-data",
           probe=PROBE_UBUNTU),
    _entry(ident="install-ubuntu-24.04-manual",
           label="Ubuntu Server 24.04 (manual)", os_family="ubuntu",
           manual=True, probe=PROBE_UBUNTU),
    _entry(ident="install-rocky-9.4", label="Rocky Linux 9.4",
           os_family="rocky", answer_file="rocky.ks", probe=PROBE_RHEL),
    _entry(ident="install-tool", label="SystemRescue", os_family="tool",
           probe=PROBE_EMPTY),
]


def test_menu_is_netbootxyz_shaped():
    script = nbx_menu.render_menu(
        ENTRIES, media_base_url=BASE, default_ident="install-ubuntu-24.04",
        upstream_url="https://boot.netboot.xyz/menu.ipxe")
    assert script.startswith("#!ipxe")
    # 架构探测（上游约定）
    assert "cpuid --ext 29 && set arch x86_64 || set arch i386" in script
    # 层级菜单 + 退出链
    assert ":main_menu" in script
    assert ":menu-Ubuntu" in script and ":menu-Ubuntu_exit" in script
    assert "clear menu" in script and "exit 0" in script
    # :menu 别名：引导行错误分支写 goto menu
    assert "\n:menu\n" in script
    # 上游 chain 入口
    assert "chain --autofree https://boot.netboot.xyz/menu.ipxe" in script
    # 引导行同源
    assert f"inst.repo={BASE}/pxe/eiso/id/1/" in script
    assert f"ds=nocloud-net;s={UA}/ubuntu-24.04-user-data/" in script
    # 超时默认项落在无人值守条目上
    assert "set default install-ubuntu-24.04" in script


def test_menu_text_is_ascii_only():
    script = nbx_menu.render_menu(ENTRIES, media_base_url=BASE)
    bad = nbx_menu.find_non_ascii_display_lines(script)
    assert bad == []


def test_menu_entries_are_unique_labels():
    """同家族多版本时 ident 不能重复（iPXE :label 会互相覆盖）。"""
    dupes = [
        _entry(ident="install-rocky-9", label="Rocky 9", os_family="rocky",
               probe=PROBE_RHEL),
        _entry(ident="install-rocky-9", label="Rocky 9 again",
               os_family="rocky", probe=PROBE_RHEL),
    ]
    script = nbx_menu.render_menu(dupes, media_base_url=BASE)
    assert ":install-rocky-9\n" in script
    assert ":install-rocky-9-2\n" in script


def test_bound_client_skips_the_menu():
    """单机（MAC）绑定：直接进该条目引导行，不出菜单。"""
    script = nbx_menu.render_menu(ENTRIES, media_base_url=BASE,
                                  bind_ident="install-rocky-9.4")
    assert script.startswith("#!ipxe")
    assert "choose" not in script
    assert not any(l.startswith("menu ") for l in script.splitlines())
    assert f"inst.repo={BASE}/pxe/eiso/id/1/" in script
    assert f"inst.ks={UA}/rocky.ks" in script
    # 引导行里的 goto failed 必须有落点
    assert ":failed" in script


def test_unknown_bind_falls_back_to_menu():
    script = nbx_menu.render_menu(ENTRIES, media_base_url=BASE,
                                  bind_ident="nope")
    assert ":main_menu" in script


def test_group_titles_are_ascii():
    for family in ("ubuntu", "debian", "rocky", "alma", "openeuler", "kylin",
                   "opensuse", "sles", "fedora", "esxi", "windows"):
        title = nbx_menu.group_title(family)
        assert title and title.isascii(), (family, title)
    assert nbx_menu.group_title("unknown-thing") == "Other"


def test_entry_boot_lines_accepts_dict_probe():
    """probe 以 dict 形式给出（菜单模板/前端预览的常见形态）。"""
    entry = _entry(ident="install-rocky-9.4", label="Rocky", os_family="rocky",
                   answer_file="rocky.ks", probe=PROBE_RHEL)
    lines = nbx_menu.entry_boot_lines(BASE, UA, entry)
    assert any(f"inst.repo={BASE}/pxe/eiso/id/1/" in l for l in lines)
