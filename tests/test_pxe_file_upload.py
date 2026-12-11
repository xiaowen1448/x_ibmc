"""安装源文件上传：安全相对子路径的回归测试。

wimboot 的 Windows 五件套按 ``x64/bootmgr``、``x64/boot/bcd`` 这样的目录
结构摆放（netboot.xyz 的 ``${win_base_url}/${win_arch}/...``），原来
``_safe_upload_name`` 一律拒绝含路径的文件名，运营方就没法经界面上传，
只能手工 FTP。这里放开到"安全相对子路径"，但保留落盘后的包含性校验。

全部用例用临时目录，不连真实设备。
"""

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.api.routes import pxe_provision as prov        # noqa: E402


@pytest.mark.parametrize("raw,expected", [
    ("bootmgr", "bootmgr"),
    ("x64/bootmgr", "x64/bootmgr"),
    ("x64/boot/bcd", "x64/boot/bcd"),
    ("x64\\boot\\bcd", "x64/boot/bcd"),          # Windows 风格分隔符
    ("./x64/boot.sdi", "x64/boot.sdi"),
    ("a//b", "a/b"),
])
def test_safe_upload_name_accepts_relative_subpaths(raw, expected):
    assert prov._safe_upload_name(raw) == expected


@pytest.mark.parametrize("raw", [
    "", None, "   ",
    "/etc/passwd",
    "C:/Windows/system32",
    "../escape",
    "x64/../../escape",
    "..",
    ".hidden",
    "x64/.hidden",
    "a/./../b",
])
def test_safe_upload_name_rejects_traversal(raw):
    with pytest.raises(Exception):
        prov._safe_upload_name(raw)


def test_dedup_target_creates_parent_dirs(tmp_path):
    dst = prov._dedup_target(tmp_path, "x64/boot/bcd")
    assert dst.parent.is_dir()
    assert dst.name == "bcd"

    dst.write_bytes(b"first")
    again = prov._dedup_target(tmp_path, "x64/boot/bcd")
    assert again.name == "bcd_1"
    assert again.parent == dst.parent


def test_dedup_target_flat_name_unchanged(tmp_path):
    dst = prov._dedup_target(tmp_path, "bootmgr")
    assert dst == tmp_path / "bootmgr"
    dst.write_bytes(b"x")
    assert prov._dedup_target(tmp_path, "bootmgr").name == "bootmgr_1"
