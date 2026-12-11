"""直启架构下引导菜单多操作系统无人值守的回归测试。

覆盖的正是"抛弃解包、改用 eiso 按需读直启"之后必须仍然成立的行为：

1. **Windows**：wimboot 五件套（bootmgr / bootmgr.efi / bcd / boot.sdi /
   boot.wim）+ autounattend.xml，且全部取自 eiso 按需读，不再有
   ``pxe/images/<dir>/x64/...`` 提取物；大小写回退链保留。
2. **Ubuntu**：``url=`` 整块进内存 + autoinstall
   + ``ds=nocloud-net;s=``；切到 ``url=`` 档时走整块 ISO 进内存。
3. **RHEL 系**：``inst.repo=<eiso 根>`` + ``inst.ks=``（零解包）。
4. **Debian / SUSE**：preseed / autoyast 参数照发。
5. **ESXi**：chain bootx64.efi + mboot.c32 + 动态 boot.cfg。
6. **generic / 工具盘**：直接 ``sanboot`` 整块 ISO。
7. **默认项**：装机家族排在工具盘前面；``default_iso_id`` 能指定默认镜像。
"""

import sys
from pathlib import Path
from typing import Any, Optional

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.pxe_local import eiso, menu  # noqa: E402

BASE = "http://10.1.0.2:8787"

# 每个家族的 ISO 内部布局（与真实介质的目录结构一致）
_ISO_TREES: dict[str, dict[str, Any]] = {
    "ubuntu-24.04-live-server-amd64.iso": {
        "kernel": "/casper/vmlinuz", "initrd": "/casper/initrd",
        "repo": True,
    },
    "ubuntu-24.04-desktop-amd64.iso": {
        "kernel": "/casper/vmlinuz", "initrd": "/casper/initrd",
        "repo": True,
    },
    "Rocky-9.4-x86_64-dvd.iso": {
        "kernel": "/images/pxeboot/vmlinuz",
        "initrd": "/images/pxeboot/initrd.img",
        "repo": True, "treeinfo": True,
    },
    "Fedora-Server-41.iso": {
        "kernel": "/images/pxeboot/vmlinuz",
        "initrd": "/images/pxeboot/initrd.img",
        "repo": True, "treeinfo": True,
    },
    "openSUSE-Leap-15.6-DVD-x86_64.iso": {
        "kernel": "/boot/x86_64/loader/linux",
        "initrd": "/boot/x86_64/loader/initrd",
        "repo": False,
    },
    "debian-12.5.0-amd64-netinst.iso": {
        "kernel": "/install.amd/vmlinuz",
        "initrd": "/install.amd/initrd.gz",
        "repo": False,
    },
    "cn_windows_server_2022_x64.iso": {
        "kernel": "", "initrd": "", "repo": False,
        "windows": {
            "bootmgr": "/bootmgr", "bootmgr.efi": "/bootmgr.efi",
            "bcd": "/boot/bcd", "boot.sdi": "/boot/boot.sdi",
            "boot.wim": "/sources/boot.wim",
        },
    },
    "ESXi-7.0U3m.iso": {
        "kernel": "", "initrd": "", "repo": False,
        "esxi": {"boot.cfg": "/boot.cfg", "mboot.c32": "/mboot.c32",
                 "bootx64.efi": "/efi/boot/bootx64.efi"},
    },
    "systemrescue-13.03-amd64.iso": {
        "kernel": "", "initrd": "", "repo": False,
    },
}

# ISO 文件名 → eiso 虚拟 ID（_FakeIndex 按 _ISO_TREES 顺序分配）
_ISO_IDS = {
    "ubuntu-24.04-live-server-amd64.iso": 1,
    "ubuntu-24.04-desktop-amd64.iso": 2,
    "Rocky-9.4-x86_64-dvd.iso": 3,
    "Fedora-Server-41.iso": 4,
    "openSUSE-Leap-15.6-DVD-x86_64.iso": 5,
    "debian-12.5.0-amd64-netinst.iso": 6,
    "cn_windows_server_2022_x64.iso": 7,
    "ESXi-7.0U3m.iso": 8,
    "systemrescue-13.03-amd64.iso": 9,
}

_ISO_FAMILY = {
    "ubuntu-24.04-live-server-amd64.iso": ("ubuntu", "24.04"),
    "ubuntu-24.04-desktop-amd64.iso": ("ubuntu-desktop", "24.04"),
    "Rocky-9.4-x86_64-dvd.iso": ("rocky", "9.4"),
    "Fedora-Server-41.iso": ("fedora", "41"),
    "openSUSE-Leap-15.6-DVD-x86_64.iso": ("opensuse", "15.6"),
    "debian-12.5.0-amd64-netinst.iso": ("debian", "12.5.0"),
    "cn_windows_server_2022_x64.iso": ("windows-server", "2022"),
    "ESXi-7.0U3m.iso": ("esxi", "7.0"),
    "systemrescue-13.03-amd64.iso": ("generic", ""),
}


class _FakeHandle:
    """最小 IsoHandle 替身：按字典回答 listdir / stat / open_file。"""

    def __init__(self, spec: dict[str, Any], path: Path):
        self.spec = spec
        self.path = path
        self.kind = "joliet_path"

    def _children(self, inner: str) -> dict[str, bool]:
        """目录 → {名字: 是否目录}。"""
        out: dict[str, bool] = {}
        base = "" if inner in ("", "/") else inner.strip("/") + "/"
        keys = [self.spec.get("kernel"), self.spec.get("initrd")]
        keys += list((self.spec.get("windows") or {}).values())
        keys += list((self.spec.get("esxi") or {}).values())
        if self.spec.get("treeinfo"):
            keys.append("/.treeinfo")
        for key in keys:
            if not key:
                continue
            rel = key.strip("/")
            if not rel.startswith(base):
                continue
            rest = rel[len(base):]
            if not rest:
                continue
            out[rest.split("/")[0]] = ("/" in rest)
        return out

    def listdir(self, inner: str) -> Optional[list]:
        from xibmc.pxe_local.eiso import EisoEntry

        kids = self._children(inner)
        if not kids and inner != "/":
            return None
        return [EisoEntry(name=n, is_dir=d, real=n) for n, d in kids.items()]

    def stat(self, inner: str) -> Optional[Any]:
        from xibmc.pxe_local.eiso import EisoEntry

        parent, _, name = inner.rstrip("/").rpartition("/")
        entries = self.listdir(parent or "/") or []
        for entry in entries:
            if entry.name.lower() == name.lower():
                return entry
        return None

    def open_file(self, inner: str):
        return None

    def read_all(self, inner: str):
        return None


class _FakeIndex:
    def __init__(self, names: list[str]):
        self.refs = {}
        for index, name in enumerate(names, 1):
            self.refs[name] = eiso.EisoRef(
                iso_id=index, pmd5=f"{index:032x}", rel_path=name,
                filename=name, size=1024, mtime=0.0)

    def by_rel(self, rel_path: str):
        return self.refs.get((rel_path or "").replace("\\", "/"))

    def resolve(self, key: str):
        text = str(key or "").strip().lower()
        if text.isdigit():
            for ref in self.refs.values():
                if str(ref.iso_id) == text:
                    return ref
        for ref in self.refs.values():
            if ref.pmd5 == text:
                return ref
        return None

    def entries(self):
        return list(self.refs.values())

    def open(self, key: str):
        ref = self.resolve(key)
        if ref is None:
            return None
        return _FakeHandle(_ISO_TREES.get(ref.filename, {}),
                           Path("/fake") / ref.filename)


@pytest.fixture
def fake_isos(monkeypatch):
    """把 eiso 索引换成合成 ISO 表，并重置探测缓存。"""
    from xibmc.pxe_local import nbx

    names = list(_ISO_TREES)
    index = _FakeIndex(names)
    monkeypatch.setattr(eiso, "index", lambda: index)
    monkeypatch.setattr(eiso, "_INDEX", index)
    # 探测缓存按 (路径, mtime, size) 命中，fake 路径固定 → 每个用例 fresh
    nbx._PROBE_CACHE = nbx._ProbeCache()
    return index


def _records(names: list[str]) -> list[dict[str, Any]]:
    out = []
    for name in names:
        family, version = _ISO_FAMILY[name]
        out.append({
            "id": abs(hash(name)) % 100000,
            "filename": name,
            "display_name": Path(name).stem,
            "os_family": family,
            "version": version,
            "size_bytes": 1024,
            "status": "ready",
        })
    return out


def _menu(names, unattended_files=(), default_iso_id="", **kw):
    return menu.default_menu(
        media_base_url=BASE, tftp_url_base="tftp://10.1.0.2",
        isos=_records(names), unattended=list(unattended_files),
        default_iso_id=default_iso_id, **kw)


def _block(script: str, ident: str) -> str:
    for chunk in script.split("\n:"):
        if chunk.startswith(ident):
            return ":" + chunk
    raise AssertionError(f"菜单里没有 :{ident}")


# ------------------------- Windows：wimboot 五件套 -------------------------

def test_windows_entry_uses_wimboot_five_piece_chain(fake_isos):
    script = _menu(["cn_windows_server_2022_x64.iso"],
                   ["windows-server-2022-autounattend.xml"])
    block = _block(script, "install-windows-server")
    assert f"kernel {BASE}/pxe/soft/wimboot" in block
    # 五件套全部走 eiso 按需读，不再是提取物目录
    for name in ("bootmgr", "bootmgr.efi", "bcd", "boot.sdi", "boot.wim"):
        assert f"initrd -n {name} " in block, f"缺少 {name}"
    assert f"{BASE}/pxe/eiso/id/7/sources/boot.wim" in block
    # 大小写回退链：boot/bcd 失败时试 Boot/BCD
    assert "/boot/bcd " in block and "/Boot/bcd " in block
    assert "/boot/boot.sdi " in block and "/Boot/boot.sdi " in block
    # 提取物目录不该再出现
    assert "/pxe/images/" not in block


def test_windows_entry_carries_autounattend(fake_isos):
    script = _menu(["cn_windows_server_2022_x64.iso"],
                   ["windows-server-2022-autounattend.xml"])
    block = _block(script, "install-windows-server")
    assert (f"initrd -n autounattend.xml {BASE}/pxe/unattended/"
            "windows-server-2022-autounattend.xml autounattend.xml") in block


def test_windows_entry_warns_when_no_answer_file(fake_isos):
    script = _menu(["cn_windows_server_2022_x64.iso"], [])
    block = _block(script, "install-windows-server")
    assert "no autounattend file" in block


# ------------------------- Ubuntu：url= 档（stock iPXE） -------------------------

def test_ubuntu_entry_uses_url_mode_from_eiso(fake_isos):
    """Ubuntu：kernel/initrd 走 eiso，squashfs 用 url= 进 tmpfs（stock iPXE）。"""
    script = _menu(["ubuntu-24.04-live-server-amd64.iso"],
                   ["ubuntu-24.04-user-data"])
    block = _block(script, "install-ubuntu-24.04")
    # 不再需要改版 ROM 的 HTTP 块设备：整块 ISO 走 url= 进内存
    assert "sanhook" not in block
    assert "root=/dev/ram0 ramdisk_size=" in block
    assert f"url={BASE}/pxe/riso/id/1.iso" in block
    assert (f"kernel {BASE}/pxe/eiso/id/1/casper/vmlinuz ip=dhcp autoinstall "
            "root=/dev/ram0 ramdisk_size=" in block)
    assert "cloud-config-url=/dev/null " in block
    assert (f"ds=nocloud-net;s={BASE}/pxe/unattended/ubuntu-24.04-user-data/ ---"
            in block)
    assert f"initrd {BASE}/pxe/eiso/id/1/casper/initrd" in block
    assert "autoinstall" in block


def test_ubuntu_manual_entry_drops_answer_file(fake_isos, monkeypatch):
    from xibmc.pxe_local import nbx
    script = _menu(["ubuntu-24.04-live-server-amd64.iso"],
                   ["ubuntu-24.04-user-data"])
    block = _block(script, "install-ubuntu-24.04-manual")
    assert "autoinstall" not in block
    assert "ds=nocloud-net" not in block
    # 内核与安装源仍然一致（交互式安装也导得动）
    assert f"kernel {BASE}/pxe/eiso/id/1/casper/vmlinuz ip=dhcp" in block
    assert f"url={BASE}/pxe/riso/id/1.iso" in block


# ------------------------- RHEL 系：inst.repo 指向 eiso -------------------------

@pytest.mark.parametrize("name,ident", [
    ("Rocky-9.4-x86_64-dvd.iso", "install-rocky-9.4"),
    ("Fedora-Server-41.iso", "install-fedora-41"),
])
def test_rhel_entry_points_inst_repo_at_eiso(fake_isos, name, ident):
    script = _menu([name], ["rocky-9.4.ks"])
    block = _block(script, ident)
    # 安装源就是 ISO 根（anaconda 按需读 Packages/repodata），零解包
    eid = _ISO_IDS[name]
    assert f"ip=dhcp inst.repo={BASE}/pxe/eiso/id/{eid}/" in block
    assert f"initrd {BASE}/pxe/eiso/id/{eid}/images/pxeboot/initrd.img" in block
    assert "/pxe/tree/" not in block
    assert "/pxe/images/" not in block


def test_rhel_entry_carries_kickstart(fake_isos):
    script = _menu(["Rocky-9.4-x86_64-dvd.iso"], ["rocky-9.4.ks"])
    block = _block(script, "install-rocky-9.4")
    assert f"inst.ks={BASE}/pxe/unattended/rocky-9.4.ks" in block


# ------------------------- Debian / SUSE -------------------------

def test_debian_entry_uses_preseed(fake_isos):
    script = _menu(["debian-12.5.0-amd64-netinst.iso"], ["debian-12.5.0-preseed.cfg"])
    block = _block(script, "install-debian-12.5.0")
    assert "auto=true priority=critical ip=dhcp" in block
    assert f"auto url={BASE}/pxe/unattended/debian-12.5.0-preseed.cfg" in block
    assert f"kernel {BASE}/pxe/eiso/id/6/install.amd/vmlinuz" in block


def test_suse_entry_uses_autoyast(fake_isos):
    script = _menu(["openSUSE-Leap-15.6-DVD-x86_64.iso"], ["autoyast.xml"])
    block = _block(script, "install-opensuse-15.6")
    assert f"autoyast={BASE}/pxe/unattended/autoyast.xml" in block
    assert f"kernel {BASE}/pxe/eiso/id/5/boot/x86_64/loader/linux" in block


# ------------------------- ESXi -------------------------

def test_esxi_entry_chains_bootx64_and_mboot(fake_isos):
    script = _menu(["ESXi-7.0U3m.iso"], ["esxi-7.0.ks"])
    block = _block(script, "install-esxi-7.0")
    assert f"chain {BASE}/pxe/eiso/id/8/efi/boot/bootx64.efi " \
           f"-c {BASE}/pxe/esxi-boot.cfg?iso_id=8" in block
    assert f"kernel {BASE}/pxe/eiso/id/8/mboot.c32 " \
           f"-c {BASE}/pxe/esxi-boot.cfg?iso_id=8" in block
    assert f"initrd -n ks.cfg {BASE}/pxe/unattended/esxi-7.0.ks ks.cfg" in block


# ------------------------- generic / 工具盘：提示 + 上游菜单 -------------------------

def test_generic_iso_is_booted_as_is(fake_isos, monkeypatch):
    """工具盘（无内核/initrd）：给明确提示，不再尝试整块 sanboot。"""
    from xibmc.pxe_local import nbx
    script = _menu(["systemrescue-13.03-amd64.iso"])
    block = _block(script, "install-generic")
    # 没有内核可探时不能发 kernel/initrd 死条目
    assert "kernel http" not in block
    # stock iPXE 没有 HTTP 块设备：整块 sanboot 必烂屏，改为可读提示
    assert "sanboot" not in block
    assert "no kernel/initrd inside this ISO" in block


def test_generic_iso_gets_readable_hint(fake_isos, monkeypatch):
    """无内核/initrd 的介质：不发 sanboot，给可读提示。"""
    from xibmc.pxe_local import nbx
    script = _menu(["systemrescue-13.03-amd64.iso"])
    block = _block(script, "install-generic")
    assert "sanboot http" not in block
    assert "no kernel/initrd inside this ISO" in block
    assert "upstream netboot.xyz" in block


# ------------------------- 默认项 / 排序 / 幽灵记录 -------------------------

def test_default_entry_prefers_install_family(fake_isos):
    """工具盘不能成为"超时直接开装"的默认项。"""
    names = ["systemrescue-13.03-amd64.iso", "Rocky-9.4-x86_64-dvd.iso"]
    script = _menu(names)
    assert "set default install-rocky-9.4" in script


def test_default_iso_id_pins_the_default_entry(fake_isos):
    names = ["Rocky-9.4-x86_64-dvd.iso", "ubuntu-24.04-live-server-amd64.iso"]
    script = _menu(names, default_iso_id="1")
    assert "set default install-ubuntu-24.04" in script


def test_ghost_records_are_skipped(fake_isos):
    """ISO 目录里没有的文件不该进菜单（会发必然 404 的条目）。"""
    records = _records(["Rocky-9.4-x86_64-dvd.iso"])
    records.append({"id": 999, "filename": "gone.iso",
                    "display_name": "Gone", "os_family": "rocky",
                    "version": "9", "status": "ready"})
    script = menu.default_menu(media_base_url=BASE, isos=records,
                               unattended=[])
    assert "gone.iso" not in script
    assert ":install-rocky-9.4" in script


def test_interactive_toggle_removes_manual_entries(fake_isos):
    script = _menu(["Rocky-9.4-x86_64-dvd.iso"], interactive=False)
    assert "install-rocky-9.4-manual" not in script
    assert ":install-rocky-9.4" in script
