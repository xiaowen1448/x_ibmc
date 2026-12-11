"""测试共用的合成 ISO 替身。

直启架构下菜单渲染要打开 ISO 现场探测引导文件。单元测试不可能带一整套
真实 ISO，这里用字典描述"ISO 内部布局"，配一个最小 ``IsoHandle`` 替身：

* ``listdir`` / ``stat`` 按字典回答（目录树由文件路径推导）；
* ``open_file`` / ``read_all`` 返回 None——探测路径用不到内容，
  需要内容的用例（eiso 字节级读取）走 tests/test_eiso.py 的真实 ISO。

``fake_index`` 夹具把 ``eiso.index()`` 换成替身并清掉探测缓存，
因此每个用例看到的 ISO 集合是确定的，与开发机上放了什么无关。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Optional

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.pxe_local import eiso  # noqa: E402


def make_spec(kernel: str = "", initrd: str = "", *, repo: bool = False,
              treeinfo: bool = False, windows: Optional[dict] = None,
              esxi: Optional[dict] = None) -> dict[str, Any]:
    """一份 ISO 的内部布局描述。"""
    return {"kernel": kernel, "initrd": initrd, "repo": repo,
            "treeinfo": treeinfo, "windows": windows or {}, "esxi": esxi or {}}


class FakeHandle:
    """最小 ``IsoHandle`` 替身。"""

    def __init__(self, spec: dict[str, Any], path: Path):
        self.spec = spec
        self.path = path
        self.kind = "joliet_path"

    def _children(self, inner: str) -> dict[str, bool]:
        out: dict[str, bool] = {}
        base = "" if inner in ("", "/") else inner.strip("/") + "/"
        keys = [self.spec.get("kernel"), self.spec.get("initrd")]
        keys += list((self.spec.get("windows") or {}).values())
        keys += list((self.spec.get("esxi") or {}).values())
        if self.spec.get("treeinfo"):
            keys.append("/.treeinfo")
        if self.spec.get("repo"):
            keys.append("/repodata/repomd.xml")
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
        kids = self._children(inner)
        if not kids and inner not in ("", "/"):
            return None
        return [eiso.EisoEntry(name=n, is_dir=d, real=n)
                for n, d in sorted(kids.items())]

    def stat(self, inner: str) -> Optional[Any]:
        parent, _, name = (inner or "").rstrip("/").rpartition("/")
        for entry in self.listdir(parent or "/") or []:
            if entry.name.lower() == name.lower():
                return entry
        return None

    def open_file(self, inner: str):
        return None

    def read_all(self, inner: str):
        return None


class FakeIndex:
    """按 ``{文件名: spec}`` 顺序分配 eiso 虚拟 ID 的替身索引。"""

    def __init__(self, trees: dict[str, dict[str, Any]]):
        self.refs: dict[str, eiso.EisoRef] = {}
        for index, (name, spec) in enumerate(trees.items(), 1):
            self.refs[name] = eiso.EisoRef(
                iso_id=index, pmd5=f"{index:032x}", rel_path=name,
                filename=name, size=1024, mtime=0.0)
        self.trees = trees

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
        return FakeHandle(self.trees.get(ref.filename, {}),
                          Path("/fake") / ref.filename)


@pytest.fixture
def fake_index(monkeypatch):
    """把 ``eiso.index()`` 换成由 ``trees`` 参数驱动的替身。

    用法::

        def test_x(fake_index):
            fake_index({"ubuntu-24.04.iso": make_spec("/casper/vmlinuz",
                                                      "/casper/initrd")})
    """
    from xibmc.pxe_local import nbx

    holder: dict[str, FakeIndex] = {}

    def _install(trees: dict[str, dict[str, Any]]) -> FakeIndex:
        index = FakeIndex(trees)
        monkeypatch.setattr(eiso, "index", lambda: index)
        monkeypatch.setattr(eiso, "_INDEX", index)
        # 探测缓存按 (路径, mtime, size) 命中，fake 路径固定 → 必须换新的。
        # 用 monkeypatch 换，避免用例结束后把一个装满假探测结果的缓存
        # 留给后面的用例（假 ref 的 mtime/size 全同，同名文件会撞键）。
        monkeypatch.setattr(nbx, "_PROBE_CACHE", nbx._ProbeCache())
        holder["index"] = index
        return index

    yield _install
    eiso.reset_index()


# 常用家族的 ISO 布局（与真实介质一致）
UBUNTU_SERVER = make_spec("/casper/vmlinuz", "/casper/initrd", repo=True)
UBUNTU_DESKTOP = make_spec("/casper/vmlinuz", "/casper/initrd", repo=True)
RHEL_DVD = make_spec("/images/pxeboot/vmlinuz", "/images/pxeboot/initrd.img",
                     repo=True, treeinfo=True)
SUSE_DVD = make_spec("/boot/x86_64/loader/linux", "/boot/x86_64/loader/initrd")
DEBIAN_NETINST = make_spec("/install.amd/vmlinuz", "/install.amd/initrd.gz")
WINDOWS = make_spec(windows={
    "bootmgr": "/bootmgr", "bootmgr.efi": "/bootmgr.efi",
    "bcd": "/boot/bcd", "boot.sdi": "/boot/boot.sdi",
    "boot.wim": "/sources/boot.wim"})
ESXI = make_spec(esxi={"boot.cfg": "/boot.cfg", "mboot.c32": "/mboot.c32",
                       "bootx64.efi": "/efi/boot/bootx64.efi"})
LIVE_TOOL = make_spec()
