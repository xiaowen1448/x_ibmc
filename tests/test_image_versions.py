"""镜像版本目录体系（image_versions）的用例。

解包相关的用例随整盘解包一起删除——直启架构下没有"提取到
images 目录"这一步，对应覆盖面见 tests/test_eiso.py。
"""

import os
from pathlib import Path

import pytest

from xibmc import config
from xibmc.imaging import image_versions as iv

IMAGES_ROOT = config.DATA_DIR / "images"


# ---------------------------------------------------------------- key 编解码

def test_image_key_roundtrip():
    assert iv.image_key("ubuntu", "24.04") == "ubuntu-24.04"
    assert iv.image_key("ubuntu", "") == "ubuntu"
    assert iv.parse_image_key("ubuntu-24.04") == ("ubuntu", "24.04")
    assert iv.parse_image_key("ubuntu") == ("ubuntu", "")


def test_parse_image_key_prefers_longest_os_type():
    # ubuntu-desktop 必须先于 ubuntu 匹配，否则版本会变成 "desktop-22.04"
    assert iv.parse_image_key("ubuntu-desktop-22.04") == ("ubuntu-desktop", "22.04")
    assert iv.parse_image_key("windows-server-2012") == ("windows-server", "2012")
    assert iv.parse_image_key("windows-10") == ("windows", "10")


def test_parse_image_key_unknown_prefix():
    assert iv.parse_image_key("mycustom-1.0") == ("mycustom", "1.0")
    assert iv.parse_image_key("") == ("", "")


# ---------------------------------------------------------------- 版本号提取

@pytest.mark.parametrize("name,expected", [
    ("ubuntu-24.04-live-server-amd64.iso", "24.04"),
    ("CentOS-7-x86_64-DVD-1804.iso", "7"),
    ("openEuler-24.03-LTS-SP4-x86_64.iso", "24.03"),
    ("Kylin-Server-V10-SP3-xxx.iso", "10"),
    ("cn_windows_server_2012_r2.iso", "2012"),
    ("ESXi-7.0U3m-21686933.iso", "7.0"),
    ("debian-12.5.0-amd64-netinst.iso", "12.5.0"),
    ("weird-name.iso", ""),
])
def test_version_of(name, expected):
    assert iv.version_of(name) == expected


def test_sanitize_version_rejects_path_traversal():
    assert iv.sanitize_version("../../etc") in ("etc", "")
    assert "/" not in iv.sanitize_version("24.04/../..")
    assert iv.sanitize_version(None) == ""


# ---------------------------------------------------------------- 目录扫描

@pytest.fixture
def images_root(tmp_path, monkeypatch):
    """把 IMAGES_ROOT 指到临时目录，构造新旧两种布局。"""
    root = tmp_path / "images"
    root.mkdir()
    monkeypatch.setattr(iv, "IMAGES_ROOT", root)
    return root


def _mkimg(directory: Path, *, linux=True, size=1024):
    directory.mkdir(parents=True, exist_ok=True)
    if linux:
        (directory / "vmlinuz").write_bytes(b"x" * size)
        (directory / "initrd.img").write_bytes(b"y" * size)
    else:
        (directory / "boot.wim").write_bytes(b"w" * size)


def test_list_images_supports_legacy_and_versioned_layout(images_root):
    _mkimg(images_root / "ubuntu")                 # 旧布局：无版本
    _mkimg(images_root / "ubuntu-22.04")           # 新布局：带版本
    _mkimg(images_root / "windows-server-2012", linux=False)

    records = {r["key"]: r for r in iv.list_images()}
    assert set(records) == {"ubuntu", "ubuntu-22.04", "windows-server-2012"}

    assert records["ubuntu"]["legacy"] is True
    assert records["ubuntu"]["version"] == ""
    assert records["ubuntu-22.04"]["version"] == "22.04"
    assert records["ubuntu-22.04"]["os_type"] == "ubuntu"
    assert records["ubuntu-22.04"]["boot_ready"] is True
    assert records["windows-server-2012"]["has_wim"] is True
    assert records["windows-server-2012"]["has_kernel"] is False


def test_list_images_accepts_nested_os_type_dirs(images_root):
    """两层布局 <os_type>/<version> 也要能寻址（手工归档目录）。"""
    _mkimg(images_root / "ubuntu" / "24.04")

    records = {r["key"]: r for r in iv.list_images()}
    assert "ubuntu-24.04" in records
    assert iv.resolve_dir("ubuntu-24.04") == images_root / "ubuntu" / "24.04"


def test_same_family_two_versions_coexist(images_root):
    """同家族不同版本不再互相覆盖（W1 的核心诉求）。"""
    _mkimg(images_root / "ubuntu-22.04", size=2048)
    _mkimg(images_root / "ubuntu-24.04", size=4096)

    by_key = {r["key"]: r for r in iv.list_images()}
    assert by_key["ubuntu-22.04"]["size_bytes"] == 2048 * 2
    assert by_key["ubuntu-24.04"]["size_bytes"] == 4096 * 2
    assert iv.latest_key("ubuntu") == "ubuntu-24.04"


def test_latest_key_falls_back_to_legacy_dir(images_root):
    _mkimg(images_root / "centos")
    assert iv.latest_key("centos") == "centos"


def test_latest_key_missing_family(images_root):
    assert iv.latest_key("rocky") == "rocky"


def test_versions_by_os_type_groups(images_root):
    _mkimg(images_root / "ubuntu")
    _mkimg(images_root / "ubuntu-24.04")
    grouped = iv.versions_by_os_type()
    assert [r["key"] for r in grouped["ubuntu"]] == ["ubuntu", "ubuntu-24.04"]
