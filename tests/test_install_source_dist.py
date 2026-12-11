"""安装源分发（ISO 经 HTTP）与 live-ISO 内存需求的回归测试。

两个现场失败（直启架构下仍然要成立）：

1. **openEuler 24.03**：``anaconda: failed to fetch stage2 from
   http://.../media/iso/openEuler-....iso`` 然后掉进 dracut emergency shell。
   日志里同时有一串 ``<iso>/.treeinfo`` / ``<iso>/LiveOS/squashfs.img`` 的
   404——那是 dracut 把 ``inst.repo`` 的 URL 当成**目录**在探。
   根因：``/media/iso/{name}`` 只注册了 GET，**HEAD 落默认 404**，
   dracut 用 HEAD 判断"这是文件还是目录"，404 就按目录走。
2. **Ubuntu Desktop**：``wget: connection closed prematurely`` 之后
   ``Unable to find a live file system on the network`` 掉进 BusyBox。
   根因：``ramdisk_size`` 写死 3500000（3.5GB），而桌面 ISO 有 5.8GB，
   下进 tmpfs 到一半就放不下。

直启重构后 Ubuntu 默认链路是 ``url=`` 整块进内存（按需读，
**不进内存**），``url=`` 退化成可选的第二档——但第二档的 ramdisk 仍然
必须按 ISO 实际大小算，否则上面第二个故障原样复现。
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import pxe as pxe_svc                                  # noqa: E402
from xibmc.api.app import create_app                               # noqa: E402
from xibmc.pxe_local import menu as menu_mod                      # noqa: E402
from xibmc.pxe_local import menu_template                          # noqa: E402
from tests.iso_builder import make_iso                             # noqa: E402
from tests.iso_fakes import UBUNTU_DESKTOP, UBUNTU_SERVER, fake_index  # noqa: E402

_MB = 1024 * 1024


@pytest.fixture
def iso_dir(tmp_path, monkeypatch):
    root = tmp_path / "isos"
    root.mkdir()
    monkeypatch.setattr(pxe_svc, "iso_dir", lambda: root)
    return root


@pytest.fixture
def client(tmp_path, monkeypatch):
    from xibmc import storage
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return TestClient(create_app())


# ------------------------- 1. HEAD / Range 必须可用 -------------------------

def test_media_iso_head_is_not_404(client, iso_dir):
    """dracut 用 HEAD 判断 inst.repo 是文件还是目录。

    只注册 GET 时 HEAD 落默认 404，dracut 便按目录去探
    ``<iso>/.treeinfo`` / ``<iso>/LiveOS/squashfs.img``，全部 404，
    最后报 "failed to fetch stage2" 掉进 emergency shell。
    """
    iso = iso_dir / "openEuler-24.03-LTS-SP4-x86_64-dvd.iso"
    iso.write_bytes(b"x" * 4096)
    resp = client.head("/media/iso/openEuler-24.03-LTS-SP4-x86_64-dvd.iso")
    assert resp.status_code == 200, resp.text
    # HEAD 只发头不发体
    assert resp.content == b""


def test_media_iso_get_supports_range(client, iso_dir):
    """安装器靠 Range 读 ISO：dracut loop 挂载按偏移读，casper 断点续传。"""
    iso = iso_dir / "ubuntu-24.04-desktop-amd64.iso"
    iso.write_bytes(b"y" * 8192)
    full = client.get("/media/iso/ubuntu-24.04-desktop-amd64.iso")
    assert full.status_code == 200 and len(full.content) == 8192

    part = client.get("/media/iso/ubuntu-24.04-desktop-amd64.iso",
                      headers={"Range": "bytes=0-1023"})
    assert part.status_code == 206
    assert len(part.content) == 1024
    assert part.headers.get("content-range") == "bytes 0-1023/8192"


def test_media_iso_missing_still_404(client, iso_dir):
    resp = client.get("/media/iso/nope.iso")
    assert resp.status_code == 404


# ------------------------- 2. ramdisk_size 按 ISO 大小算 -------------------------

@pytest.mark.parametrize("size_mb,expect_kb,expect_note", [
    (5831, 8068096, "NEED-RAM>=8GB"),      # 桌面 ISO：5831MB + 2GB 余量
    (2627, 4787200, "NEED-RAM>=5GB"),      # 服务器 ISO：2627MB + 2GB 余量
    (1500, None, ""),                       # 小 ISO：不需要提示
])
def test_ramdisk_size_scales_with_iso_size(size_mb, expect_kb, expect_note):
    """ramdisk 必须装得下整块 ISO，否则下载到一半被掐断。"""
    from xibmc.pxe_local import nbx
    kb, note = nbx.ramdisk_size_kb(size_mb * _MB)
    if expect_kb is not None:
        assert kb == expect_kb
    assert kb * 1024 > size_mb * _MB        # 都比 ISO 本身大（有余量）
    assert (expect_note in note) if expect_note else (note == "")


def test_ramdisk_size_falls_back_when_size_unknown():
    """拿不到 ISO 大小时退回旧默认值，不给坏数字。"""
    from xibmc.pxe_local import nbx
    kb, note = nbx.ramdisk_size_kb(0)
    assert kb == 3_500_000 and note == ""


# ------------------------- 3. 两条 Ubuntu 链路 -------------------------

UBUNTU_ISO = "ubuntu-24.04-live-server-amd64.iso"


def _ubuntu_records(size_bytes):
    return [{"id": 1, "filename": UBUNTU_ISO, "display_name": "Ubuntu 24.04",
             "os_family": "ubuntu", "version": "24.04",
             "size_bytes": size_bytes, "status": "ready"}]


def test_ubuntu_entry_uses_url_mode(fake_index):
    """stock iPXE（默认部署）：Ubuntu 走 url= 档，不依赖改版 ROM 能力。"""
    fake_index({UBUNTU_ISO: UBUNTU_SERVER})
    script = menu_mod.default_menu(
        media_base_url="http://10.1.0.2:8787", tftp_url_base="tftp://x",
        isos=_ubuntu_records(5831 * _MB),
        unattended=["ubuntu-24.04-user-data"])
    assert "sanhook" not in script
    assert "root=/dev/ram0 ramdisk_size=" in script
    assert f"url=http://10.1.0.2:8787/pxe/riso/id/1.iso" in script
    assert "autoinstall" in script and "ds=nocloud-net;s=" in script


def test_url_mode_sizes_ramdisk_by_iso_size(fake_index):
    """url= 档时 ramdisk_size 必须按 ISO 实际大小算（曾经的现场修复）。"""
    fake_index({UBUNTU_ISO: UBUNTU_SERVER})
    script = menu_mod.default_menu(
        media_base_url="http://10.1.0.2:8787", tftp_url_base="tftp://x",
        isos=_ubuntu_records(5831 * _MB),
        unattended=["ubuntu-24.04-user-data"])
    assert "ramdisk_size=3500000" not in script
    assert "ramdisk_size=8068096" in script      # 5831MB ISO + 2048MB 余量
    assert "NEED-RAM" in script                  # 屏幕提示需要多少内存
    assert "root=/dev/ram0" in script
    assert "cloud-config-url=/dev/null" in script
    assert f"url=http://10.1.0.2:8787/pxe/riso/id/1.iso" in script


def test_template_engine_also_sizes_ramdisk(fake_index, monkeypatch):
    """模板渲染路径同样按 ISO 大小算（现场菜单走的是模板引擎）。"""
    fake_index({UBUNTU_ISO: UBUNTU_SERVER})

    import types
    from xibmc.pxe_local import iso_catalog

    rec = types.SimpleNamespace(
        id=1, status="ready", os_family="ubuntu", version="24.04",
        boot_strategy="", filename=UBUNTU_ISO, extracted_dir="",
        size_bytes=5831 * _MB)

    class _FakeCatalog:
        def get(self, iso_id):
            return rec

    monkeypatch.setattr(iso_catalog, "ISOCatalog", _FakeCatalog)
    engine = menu_template.MenuTemplateEngine()
    tpl = {
        "name": "t",
        "entries_json": '[{"ident":"i","label":"Ubuntu","iso_id":1,'
                        '"enabled":true,"order":0}]',
        "global_settings_json": "{}",
    }
    script = engine.render_data(tpl, "http://10.1.0.2:8787")
    assert "ramdisk_size=8068096" in script


def test_rhel_entries_need_no_ram_note(fake_index):
    """RHEL 系走 inst.repo=<eiso> 按需读，不再有"整块 ISO 进内存"的提示。"""
    fake_index({"AlmaLinux-9.iso": __import__("tests.iso_fakes", fromlist=["RHEL_DVD"]).RHEL_DVD})
    script = menu_mod.default_menu(
        media_base_url="http://10.1.0.2:8787", tftp_url_base="tftp://x",
        isos=[{"id": 1, "filename": "AlmaLinux-9.iso", "display_name": "Alma 9",
               "os_family": "alma", "version": "9", "size_bytes": 2707 * _MB,
               "status": "ready"}], unattended=[])
    assert "NEED-RAM" not in script
    assert "inst.repo=http://10.1.0.2:8787/pxe/eiso/id/1/" in script
