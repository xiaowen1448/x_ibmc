"""NoCloud 种子目录（ds=nocloud-net;s= 必须指向目录）的回归测试。

现场故障：菜单模板构建器里配好 Ubuntu Server 24.04 的镜像，PXE 引导后
没有自动安装。根因是菜单拼出的种子地址是
``.../pxe/unattended/user-data/``——把无人值守目录里的**应答文件名**当成了
目录，而 cloud-init 的 nocloud-net 会在种子地址后拼 ``/user-data`` 与
``/meta-data``，客户端实际来取 ``user-data/meta-data``，全部 404，
autoinstall 拿不到种子，subiquity 退回交互式安装。

修法：serve_pxe_file 把 ``<seed>/user-data`` 映射回文件 ``<seed>``、
``<seed>/meta-data`` 映射到共享的 ``meta-data``，扁平文件名即可当种子目录用。
"""

import json
import sys
import types
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.api.routes import local_pxe                        # noqa: E402
from xibmc.pxe_local import iso_catalog                       # noqa: E402
from xibmc.pxe_local import menu_template, service            # noqa: E402
from tests.iso_fakes import UBUNTU_SERVER, fake_index         # noqa: E402


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def isolated_transfer_monitor(monkeypatch):
    """文件分发会往进程级 TransferMonitor 记账，隔离它以免影响其它用例。"""
    import xibmc.pxe_local.transfer_monitor as tm
    fresh = tm.TransferMonitor()
    monkeypatch.setattr(tm, "monitor", lambda: fresh)
    return fresh


@pytest.fixture()
def client(temp_db, isolated_transfer_monitor):
    from fastapi.testclient import TestClient
    return TestClient(create_app())


@pytest.fixture()
def unattended_root(tmp_path, monkeypatch):
    """扁平布局的无人值守目录：默认种子 + 版本化种子 + 共享 meta-data。"""
    root = tmp_path / "unattended"
    root.mkdir()
    (root / "user-data").write_text("#cloud-config\nautoinstall:\n  version: 1\n",
                                    encoding="utf-8")
    (root / "meta-data").write_text("instance-id: iid-local01\n", encoding="utf-8")
    (root / "ubuntu-24.04-user-data").write_text(
        "#cloud-config\nautoinstall:\n  version: 1\n", encoding="utf-8")
    (root / "centos.ks").write_text("install\n", encoding="utf-8")
    monkeypatch.setitem(local_pxe._SERVE_ROOTS, "unattended", lambda: root)
    return root


# ---------------------------------------------------------- 种子目录映射

def test_seed_dir_serves_user_data_and_meta_data(client, unattended_root):
    """cloud-init 取 <seed>/user-data 与 <seed>/meta-data，两者都必须是 200。"""
    ud = client.get("/pxe/unattended/user-data/user-data")
    md = client.get("/pxe/unattended/user-data/meta-data")
    assert ud.status_code == 200
    assert ud.text.startswith("#cloud-config")
    assert md.status_code == 200
    assert "instance-id" in md.text


def test_seed_dir_supports_versioned_answer_file(client, unattended_root):
    """一个镜像版本一份应答文件：ubuntu-24.04-user-data 也能当种子目录。"""
    ud = client.get("/pxe/unattended/ubuntu-24.04-user-data/user-data")
    assert ud.status_code == 200
    assert ud.text.startswith("#cloud-config")
    assert client.get(
        "/pxe/unattended/ubuntu-24.04-user-data/meta-data").status_code == 200


def test_plain_unattended_paths_unchanged(client, unattended_root):
    """原有扁平路径不受影响（RHEL 的 inst.ks= 直指文件）。"""
    assert client.get("/pxe/unattended/user-data").status_code == 200
    assert client.get("/pxe/unattended/centos.ks").text.strip() == "install"
    assert client.get("/pxe/unattended/meta-data").status_code == 200


def test_unknown_seed_dir_is_404(client, unattended_root):
    """没这个应答文件时不能伪装成 200：无人值守文件没放是真配置问题。"""
    assert client.get("/pxe/unattended/nope/user-data").status_code == 404
    assert client.get("/pxe/unattended/nope/meta-data").status_code == 404


def test_optional_nocloud_files_stubbed_under_seed_dir(client, unattended_root):
    """vendor-data / network-config 允许缺失，回空 200 而不是反复 404。"""
    for leaf in ("vendor-data", "network-config"):
        r = client.get(f"/pxe/unattended/user-data/{leaf}")
        assert r.status_code == 200, leaf
        assert r.text == ""


def test_real_subdirectory_wins_over_virtual_mapping(client, unattended_root, tmp_path):
    """<seed> 是真实子目录时按普通文件路径处理，虚拟映射不插手。"""
    sub = unattended_root / "seed-dir"
    sub.mkdir()
    (sub / "user-data").write_text("#cloud-config\nreal-dir\n", encoding="utf-8")
    r = client.get("/pxe/unattended/seed-dir/user-data")
    assert r.status_code == 200
    assert "real-dir" in r.text


# ---------------------------------------------------------- 各菜单生成器

# ---------------------------------------------------------- 版本化应答文件选取

@pytest.fixture()
def seed_dir(tmp_path, monkeypatch):
    """无人值守目录：家族默认 + 按镜像版本命名（方案脚本写入的产物）。"""
    root = tmp_path / "unattended"
    root.mkdir()
    (root / "user-data").write_text("#cloud-config\nfamily-default\n", encoding="utf-8")
    (root / "ubuntu-24.04-user-data").write_text("#cloud-config\nversioned\n",
                                                 encoding="utf-8")
    (root / "meta-data").write_text("instance-id: iid-local01\n", encoding="utf-8")
    monkeypatch.setattr(service, "UNATTENDED_ROOT", root)
    return root


def _ubuntu_engine(fake_index, version: str):
    """带一条 Ubuntu ISO 记录的模板引擎。

    直启架构下条目要打开 ISO 现场探测引导文件，因此挂一个合成 ISO 索引；
    目录记录用 SimpleNamespace 顶替（渲染只读属性）。
    """
    fake_index({"ubuntu-24.04-live-server-amd64.iso": UBUNTU_SERVER})
    rec = types.SimpleNamespace(
        id=20, status="ready", os_family="ubuntu", version=version,
        boot_strategy=iso_catalog.STRATEGY_CIFS,
        filename="ubuntu-24.04-live-server-amd64.iso",
        image_key="ubuntu", extracted_dir="ubuntu",
    )
    engine = menu_template.MenuTemplateEngine()
    engine._catalog = types.SimpleNamespace(get=lambda iso_id: rec)  # noqa: SLF001
    return engine


def _render_ubuntu(engine: menu_template.MenuTemplateEngine) -> str:
    tpl = {
        "name": "t",
        "entries_json": json.dumps([{
            "ident": "install-ubuntu", "label": "Ubuntu Server 24.04",
            "iso_id": 20, "enabled": True, "order": 0,
        }]),
        "global_settings_json": "{}",
    }
    return engine.render_data(tpl, "http://10.0.0.2:8787")


def test_guess_unattended_prefers_versioned_answer_file(seed_dir):
    engine = menu_template.MenuTemplateEngine()
    assert engine._guess_unattended("ubuntu", "ubuntu", "24.04") == \
        "ubuntu-24.04-user-data"  # noqa: SLF001


def test_guess_unattended_falls_back_to_family_default(seed_dir):
    """没有版本化文件时退回家族默认，老部署行为不变。"""
    engine = menu_template.MenuTemplateEngine()
    assert engine._guess_unattended("ubuntu", "ubuntu", "") == "user-data"  # noqa: SLF001
    assert engine._guess_unattended("centos", "centos", "7.9") is None  # noqa: SLF001


def test_guess_unattended_never_picks_meta_data(tmp_path, monkeypatch):
    """meta-data 只是 NoCloud 伴生文件，不能当独立种子（会把 meta-data 当 user-data 下发）。"""
    root = tmp_path / "only-meta"
    root.mkdir()
    (root / "meta-data").write_text("instance-id: iid-local01\n", encoding="utf-8")
    monkeypatch.setattr(service, "UNATTENDED_ROOT", root)
    engine = menu_template.MenuTemplateEngine()
    assert not engine._guess_unattended("ubuntu", "ubuntu", "")  # noqa: SLF001


def test_template_menu_references_versioned_seed(seed_dir, fake_index):
    """模板菜单引用按镜像版本写出的应答文件，而不是家族默认文件。"""
    script = _render_ubuntu(_ubuntu_engine(fake_index, "24.04"))
    assert ("ds=nocloud-net;s=http://10.0.0.2:8787/pxe/unattended/"
            "ubuntu-24.04-user-data/") in script


def test_template_menu_falls_back_to_family_seed(seed_dir, fake_index):
    """ISO 没标版本（或没有版本化文件）时用家族默认 user-data。"""
    (seed_dir / "ubuntu-24.04-user-data").unlink()
    script = _render_ubuntu(_ubuntu_engine(fake_index, ""))
    assert ("ds=nocloud-net;s=http://10.0.0.2:8787/pxe/unattended/"
            "user-data/") in script
