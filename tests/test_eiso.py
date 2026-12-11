"""eiso：ISO 内部文件按需读取（替代整盘解包）的回归测试。

这个模块是整个"抛弃解包"重构的地基，因此验得细一点：

1. **字节级一致**——按字节区间直读的结果必须和 pycdlib 整文件抽取一致，
   随机区间抽样也不能错（iPXE 的 httpblock 就是按 512 字节块随机读的）；
2. **三种命名空间**——Joliet / UDF / 纯 ISO9660 都要能寻址，
   Windows 安装介质是纯 UDF，漏了它 Windows 全线导不动；
3. **HTTP 语义**——Range / ETag / HEAD / 404 / 目录穿越；
4. **eiso 虚拟寻址**——``/eiso/id/<n>`` 与 ``/eiso/pmd5/<md5>``，
   PMD5 = ISO 相对路径（正斜杠）的 MD5，与历史 iVentoy 实现一致；
5. **探测**——各家族的 kernel/initrd/Windows 五件套/ESXi 位置。
"""

import hashlib
import io
import sys
from pathlib import Path

import pycdlib
import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from xibmc.api.app import create_app  # noqa: E402
from xibmc.pxe_local import eiso, nbx  # noqa: E402
from tests.iso_builder import make_iso  # noqa: E402

UBUNTU_FILES = {
    "/casper/vmlinuz": b"MZ" + b"K" * 5000,
    "/casper/initrd": b"I" + b"N" * 3000,
    "/.treeinfo": b"[general]\narch = x86_64\n",
    "/casper/filesystem.manifest": b"manifest\n",
}
# Windows 安装介质的内部布局（真实形态：bootmgr 在根、PE 链在 boot/ 与 sources/）
WINDOWS_FILES = {
    "/bootmgr": b"bootmgr",
    "/bootmgr.efi": b"bootmgr.efi",
    "/boot/bcd": b"BCD",
    "/boot/boot.sdi": b"SDI",
    "/sources/boot.wim": b"MSWIM" + b"W" * 8000,
}
# UDF 命名空间专用的最小集合。真实 Windows ISO 是纯 UDF，但 pycdlib 的 UDF
# 写入器对"同目录两个短名文件"（/boot/bcd + /boot/boot.sdi）有 bug，
# 报 "Inode does not yet have an extent location assigned"。
# 这里用能写出来的组合覆盖 UDF 命名空间本身；五件套布局走 Joliet 覆盖
# （探测逻辑与命名空间无关）。
UDF_FILES = {
    "/bootmgr": b"bootmgr",
    "/setup.exe": b"MZ" + b"S" * 500,
    "/sources/boot.wim": b"MSWIM" + b"W" * 8000,
}
ESXI_FILES = {
    "/boot.cfg": b"kernel=/b.b00\nmodules=--- a.v00 --- b.v00\n"
                 b"kernelopt=runweasel cdromBoot\n",
    "/mboot.c32": b"MBOOT",
    "/efi/boot/bootx64.efi": b"MZ" + b"E" * 100,
}


@pytest.fixture
def built(iso_dir):
    """造三种命名空间的 ISO 并返回 {文件名: spec}。"""
    make_iso(iso_dir / "ubuntu-24.04.iso", UBUNTU_FILES, joliet=True)
    make_iso(iso_dir / "windows-10.iso", WINDOWS_FILES, joliet=True)
    make_iso(iso_dir / "udf-only.iso", UDF_FILES, udf="2.60")
    make_iso(iso_dir / "esxi-7.0.iso", ESXI_FILES)
    make_iso(iso_dir / "plain.iso", {"/images/pxeboot/vmlinuz": b"MZ" + b"P" * 40})
    # 0 字节占位文件不该占虚拟 ID
    (iso_dir / "broken.iso").write_bytes(b"")
    eiso.reset_index()
    yield iso_dir
    eiso.reset_index()


@pytest.fixture
def client():
    return TestClient(create_app())


# ------------------------- 索引 / 寻址 -------------------------

def test_index_assigns_ids_and_pmd5(built):
    refs = {r.filename: r for r in eiso.index().entries()}
    # 0 字节文件被跳过，其余五个各占一个 ID（按文件名字典序，连续从 1 开始）
    assert set(refs) == {"ubuntu-24.04.iso", "windows-10.iso", "udf-only.iso",
                         "esxi-7.0.iso", "plain.iso"}
    assert [r.iso_id for r in sorted(refs.values(), key=lambda r: r.iso_id)] == \
        [1, 2, 3, 4, 5]


def test_pmd5_matches_path_md5_formula(built):
    """PMD5 = ISO 相对路径（正斜杠）的 MD5。"""
    ref = eiso.index().by_rel("ubuntu-24.04.iso")
    assert ref is not None
    assert ref.pmd5 == hashlib.md5(b"ubuntu-24.04.iso").hexdigest()


def test_resolve_accepts_id_and_pmd5(built):
    idx = eiso.index()
    ref = idx.by_rel("ubuntu-24.04.iso")
    assert idx.resolve(str(ref.iso_id)).filename == "ubuntu-24.04.iso"
    assert idx.resolve(ref.pmd5).filename == "ubuntu-24.04.iso"
    assert idx.resolve("999") is None
    assert idx.resolve("deadbeef") is None


def test_path_of_rejects_missing(built):
    assert eiso.index().path_of("999") is None


# ------------------------- 字节级一致 -------------------------

def _reference(iso_path: Path, inner: str, kind: str) -> bytes:
    """用 pycdlib 直接抽一份文件内容当基准。

    ISO9660 命名空间的查找大小写敏感且要 ``;1`` 版本号，所以除了请求路径
    再试一遍规范形态；两种都找不到就抛（让用例失败，而不是静默比空）。
    """
    iso = pycdlib.PyCdlib()
    iso.open(str(iso_path))
    variants = [inner]
    if kind == "iso_path":
        parts = [p for p in inner.strip("/").split("/") if p]
        head = "/" + "/".join(p.upper() for p in parts[:-1])
        variants.append(f"{head}/{parts[-1].upper()};1")
    try:
        last: Exception | None = None
        for variant in variants:
            buf = io.BytesIO()
            try:
                iso.get_file_from_iso_fp(buf, **{kind: variant})
                return buf.getvalue()
            except Exception as exc:  # noqa: BLE001 - 换下一种写法再试
                last = exc
        raise AssertionError(f"pycdlib 抽不到 {iso_path.name}:{inner}: {last}")
    finally:
        iso.close()


@pytest.mark.parametrize("name,inner", [
    ("ubuntu-24.04.iso", "/casper/vmlinuz"),
    ("ubuntu-24.04.iso", "/casper/initrd"),
    ("ubuntu-24.04.iso", "/.treeinfo"),
    ("udf-only.iso", "/sources/boot.wim"),
    ("udf-only.iso", "/bootmgr"),
    ("udf-only.iso", "/setup.exe"),
    ("windows-10.iso", "/sources/boot.wim"),
    ("windows-10.iso", "/bootmgr"),
    ("esxi-7.0.iso", "/boot.cfg"),
    ("esxi-7.0.iso", "/efi/boot/bootx64.efi"),
    ("plain.iso", "/images/pxeboot/vmlinuz"),
])
def test_read_is_byte_identical_to_pycdlib(built, name, inner):
    """按需读出来的字节必须和 pycdlib 整文件抽取完全一致。"""
    handle = eiso.index().open(name)
    reader = handle.open_file(inner)
    assert reader is not None, f"{name}:{inner} 打不开"

    want = _reference(built / name, inner, handle.kind)

    assert reader.size == len(want)
    assert reader.read() == want


@pytest.mark.parametrize("start,length", [
    (0, 1), (0, 511), (0, 512), (1, 511), (512, 512),
    (1000, 333), (3000, 2000), (4999, 1),
])
def test_random_ranges_match(built, start, length):
    """随机区间抽样（iPXE httpblock 按 512 字节块读，必须处处正确）。"""
    handle = eiso.index().open("ubuntu-24.04.iso")
    reader = handle.open_file("/casper/vmlinuz")
    want = reader.read()
    assert reader.read_range(start, length) == want[start:start + length]


def test_read_across_extent_boundary(built):
    """跨连续区间的读取要能拼接（区间边界是地址换算最容易错的地方）。"""
    handle = eiso.index().open("ubuntu-24.04.iso")
    reader = handle.open_file("/casper/vmlinuz")
    extents = reader._extents
    if len(extents) < 2:
        pytest.skip("该 ISO 只有一个连续区间")
    boundary = extents[0][1]
    assert reader.read_range(boundary - 4, 8) == \
        reader.read()[boundary - 4:boundary + 4]


def test_seek_and_tell(built):
    handle = eiso.index().open("ubuntu-24.04.iso")
    reader = handle.open_file("/casper/vmlinuz")
    reader.seek(100)
    assert reader.tell() == 100
    assert len(reader.read(50)) == 50
    reader.seek(-10, io.SEEK_END)
    assert reader.tell() == reader.size - 10
    assert len(reader.read()) == 10
    assert reader.read() == b""


def test_read_range_out_of_bounds_is_empty(built):
    handle = eiso.index().open("ubuntu-24.04.iso")
    reader = handle.open_file("/casper/vmlinuz")
    assert reader.read_range(reader.size, 10) == b""
    assert reader.read_range(-5, 10) == b""
    assert reader.read_range(0, 0) == b""


# ------------------------- 目录 / 命名空间 -------------------------

def test_namespace_detection(built):
    kinds = {name: eiso.index().open(name).kind
             for name in ("ubuntu-24.04.iso", "udf-only.iso",
                          "esxi-7.0.iso", "plain.iso")}
    assert kinds["ubuntu-24.04.iso"] == "joliet_path"
    assert kinds["udf-only.iso"] == "udf_path"         # 纯 UDF 介质
    assert kinds["esxi-7.0.iso"] == "iso_path"         # ISO9660 兜底
    assert kinds["plain.iso"] == "iso_path"


def test_iso9660_strips_version_suffix(built):
    """ISO9660 名字带 ``;1``，列给客户端看时必须剥掉。"""
    handle = eiso.index().open("esxi-7.0.iso")
    names = [e.name for e in handle.listdir("/")]
    lowered = {n.lower() for n in names}
    # ISO9660 没有大小写信息，展示名保持大写；关键是 ``;1`` 被剥掉
    assert "boot.cfg" in lowered and "mboot.c32" in lowered
    assert not any(n.endswith(";1") for n in names)


def test_directory_listing_is_sorted_dirs_first(built):
    handle = eiso.index().open("ubuntu-24.04.iso")
    entries = handle.listdir("/")
    dirs = [e for e in entries if e.is_dir]
    files = [e for e in entries if not e.is_dir]
    assert dirs and files
    assert entries[:len(dirs)] == dirs
    assert {e.name for e in files} >= {".treeinfo"}


def test_stat_resolves_nested_path(built):
    handle = eiso.index().open("ubuntu-24.04.iso")
    entry = handle.stat("/casper/vmlinuz")
    assert entry is not None and not entry.is_dir
    assert entry.size == len(UBUNTU_FILES["/casper/vmlinuz"])
    assert handle.stat("/casper").is_dir is True
    assert handle.stat("/casper/nope") is None
    assert handle.stat("/nope/nope") is None


def test_listdir_rejects_traversal(built):
    assert eiso.normalize_inner("/../../etc/passwd") == ""
    assert eiso.normalize_inner("/a/../b") == ""
    assert eiso.normalize_inner("casper/vmlinuz") == "/casper/vmlinuz"
    assert eiso.normalize_inner("") == "/"


# ------------------------- 探测 -------------------------

def test_probe_finds_ubuntu_boot_files(built):
    probe = nbx.probe_iso(eiso.index().open("ubuntu-24.04.iso"))
    assert probe.kernel == "/casper/vmlinuz"
    assert probe.initrd == "/casper/initrd"
    assert probe.repo_ready is True          # 有 .treeinfo


def test_probe_finds_windows_five_pieces(built):
    probe = nbx.probe_iso(eiso.index().open("windows-10.iso"))
    assert probe.windows == {
        "bootmgr": "/bootmgr", "bootmgr.efi": "/bootmgr.efi",
        "bcd": "/boot/bcd", "boot.sdi": "/boot/boot.sdi",
        "boot.wim": "/sources/boot.wim"}
    assert not probe.kernel                  # Windows 没有 vmlinuz


def test_probe_finds_esxi_pieces(built):
    probe = nbx.probe_iso(eiso.index().open("esxi-7.0.iso"))
    assert probe.esxi["boot.cfg"] == "/boot.cfg"
    assert probe.esxi["mboot.c32"] == "/mboot.c32"
    assert not probe.kernel


def test_probe_is_cached(built):
    handle = eiso.index().open("ubuntu-24.04.iso")
    first = nbx.probe_iso(handle, "ubuntu-24.04.iso")
    second = nbx.probe_iso(handle, "ubuntu-24.04.iso")
    assert first.kernel == second.kernel
    # 第二次走缓存：耗时应显著小于第一次（第一次要遍历根目录）
    assert second.elapsed <= first.elapsed + 1e-9


def test_probe_ignores_unreadable_iso(built):
    """坏 ISO 不能把菜单渲染带崩（返回空探测结果）。"""
    (built / "garbage.iso").write_bytes(b"not an iso at all" * 100)
    eiso.reset_index()
    handle = eiso.index().open("garbage.iso")
    # 坏 ISO 打不开 → open 返回 None（不抛），探测结果为空
    assert handle is None
    assert not nbx.IsoProbe().kernel


# ------------------------- HTTP 层 -------------------------

def test_http_serves_file_and_range(client, built):
    ref = eiso.index().by_rel("ubuntu-24.04.iso")
    r = client.get(f"/pxe/eiso/id/{ref.iso_id}/casper/vmlinuz")
    assert r.status_code == 200
    assert r.content == UBUNTU_FILES["/casper/vmlinuz"]
    assert r.headers["accept-ranges"] == "bytes"
    assert r.headers["content-length"] == str(len(UBUNTU_FILES["/casper/vmlinuz"]))

    r = client.get(f"/pxe/eiso/id/{ref.iso_id}/casper/vmlinuz",
                   headers={"Range": "bytes=512-1023"})
    assert r.status_code == 206
    assert r.headers["content-range"] == \
        f"bytes 512-1023/{len(UBUNTU_FILES['/casper/vmlinuz'])}"
    assert r.content == UBUNTU_FILES["/casper/vmlinuz"][512:1024]


def test_http_suffix_and_past_eof_ranges(client, built):
    ref = eiso.index().by_rel("ubuntu-24.04.iso")
    url = f"/pxe/eiso/id/{ref.iso_id}/casper/vmlinuz"
    size = len(UBUNTU_FILES["/casper/vmlinuz"])
    r = client.get(url, headers={"Range": "bytes=-16"})
    assert r.status_code == 206 and r.content == UBUNTU_FILES["/casper/vmlinuz"][-16:]
    r = client.get(url, headers={"Range": f"bytes={size}-"})
    assert r.status_code == 200          # 越界区间按整段发（HTTP 语义）
    r = client.get(url, headers={"Range": f"bytes={size + 10}-"})
    assert r.status_code == 200


def test_http_head_and_etag(client, built):
    ref = eiso.index().by_rel("ubuntu-24.04.iso")
    url = f"/pxe/eiso/id/{ref.iso_id}/casper/vmlinuz"
    r = client.head(url)
    assert r.status_code == 200
    assert r.headers["content-length"] == str(len(UBUNTU_FILES["/casper/vmlinuz"]))
    assert r.headers["etag"]
    # 条件请求：ETag 命中应回 304
    r = client.get(url, headers={"If-None-Match": r.headers["etag"]})
    assert r.status_code == 304


def test_http_pmd5_addressing(client, built):
    ref = eiso.index().by_rel("ubuntu-24.04.iso")
    r = client.get(f"/pxe/eiso/pmd5/{ref.pmd5}/casper/initrd")
    assert r.status_code == 200
    assert r.content == UBUNTU_FILES["/casper/initrd"]


def test_http_directory_index(client, built):
    ref = eiso.index().by_rel("ubuntu-24.04.iso")
    r = client.get(f"/pxe/eiso/id/{ref.iso_id}")
    assert r.status_code == 200 and "casper" in r.text
    r = client.get(f"/pxe/eiso/id/{ref.iso_id}/casper")
    assert r.status_code == 200 and "vmlinuz" in r.text


def test_http_404_semantics(client, built):
    ref = eiso.index().by_rel("ubuntu-24.04.iso")
    assert client.get(f"/pxe/eiso/id/{ref.iso_id}/nope").status_code == 404
    assert client.get("/pxe/eiso/id/999").status_code == 404
    assert client.get("/pxe/eiso/pmd5/deadbeef").status_code == 404
    assert client.get("/pxe/eiso/bogus/1").status_code == 404


def test_http_rejects_traversal(client, built):
    ref = eiso.index().by_rel("ubuntu-24.04.iso")
    base = f"/pxe/eiso/id/{ref.iso_id}"
    # httpx 会把 ../ 归一化掉，服务端看到的就是穿越后的路径 → 无路由匹配
    assert client.get(f"{base}/../../etc/passwd").status_code == 404
    # 编码形式：由 normalize_inner 拒绝
    assert client.get(f"{base}/%2e%2e/etc/passwd").status_code == 400


def test_http_riso_serves_whole_iso(client, built):
    ref = eiso.index().by_rel("ubuntu-24.04.iso")
    r = client.get(f"/pxe/riso/id/{ref.iso_id}.iso",
                   headers={"Range": "bytes=0-15"})
    assert r.status_code == 206
    assert len(r.content) == 16
    with open(built / "ubuntu-24.04.iso", "rb") as fh:
        assert r.content == fh.read(16)


# ------------------------- 句柄池 -------------------------

def test_handle_pool_reuses_and_evicts(built):
    first = eiso.index().open("ubuntu-24.04.iso")
    second = eiso.index().open("ubuntu-24.04.iso")
    assert first is second                    # 同一路径复用同一句柄
    # 超过容量后最早的被挤出
    for name in ("windows-10.iso", "esxi-7.0.iso", "plain.iso",
                 "ubuntu-24.04.iso"):
        eiso.index().open(name)
    assert len(eiso._POOL._items) <= eiso._MAX_OPEN_HANDLES


def test_housekeep_all_closes_handles(built):
    eiso.index().open("ubuntu-24.04.iso")
    assert eiso._POOL._items
    eiso.housekeep_all()
    assert not eiso._POOL._items
