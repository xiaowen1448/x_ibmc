"""Ubuntu autoinstall 收尾与重启行为的回归测试。

现场两个问题：
1. 装完卡在最后不重启——subiquity 的 ``run_unattended_upgrades`` 去外网拉
   安全更新，内网取不到就长时间挂着。修法：autoinstall 里 ``updates: none``。
2. 重启后继续从 PXE 引导、甚至把装好的系统重装一遍。修法：装机完成回调
   把机器标记 installed 并清掉绑定；``serve_pxe_menu`` 对已装机且无绑定的
   机器直接下发"交还固件、本地引导"的脚本。
"""

import sys
from pathlib import Path

import pytest
import yaml

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc import unattended                                 # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.api.routes import local_pxe                        # noqa: E402
from xibmc.pxe_local import client_registry                   # noqa: E402
from xibmc.pxe_local import machines                          # noqa: E402


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def client(temp_db):
    from fastapi.testclient import TestClient
    return TestClient(create_app())


def _autoinstall(**kw) -> dict:
    kw.setdefault("os_id", "ubuntu-24.04")
    res = unattended.generate_unattended_config(
        hostname="node1", admin_password="Admin@123",
        partition={"method": "structured", "disks": ["sda"], "partitions": [
            {"mount": "/boot", "size_mb": 1024, "fstype": "xfs"},
            {"mount": "/", "size_mb": 0, "fstype": "xfs"}]},
        persist=False, base_url="http://192.168.142.1:8787", **kw)
    return yaml.safe_load(res["config_content"])["autoinstall"]


# ---------------------------------------------------------- 卡在最后一步

def test_updates_value_is_valid_for_subiquity():
    """updates 只认 security / all。

    现场教训：写 none 会被 subiquity 的 Updates 控制器以
    ``Malformed autoinstall in 'updates' section`` 直接拒掉，安装都开始不了。
    """
    assert _autoinstall()["updates"] == "security"
    assert _autoinstall(extra_params={"updates": "all"})["updates"] == "all"
    # 非法值（含 none）一律回退 security，不能把非法值下发出去
    for bad in ("none", "bogus", ""):
        assert _autoinstall(extra_params={"updates": bad})["updates"] == "security"


def test_offline_install_disables_auto_updates():
    """内网装机不拉安全更新：apt 关掉自动更新，late-commands 禁掉 unattended-upgrades。"""
    ai = _autoinstall()
    assert ai["apt"]["download_updates"] is False
    assert ai["apt"]["upgrade"] is False
    assert any("unattended-upgrades" in c for c in ai["late-commands"])
    # 禁更新的命令必须容忍失败，否则会中断安装
    disable = next(c for c in ai["late-commands"] if "unattended-upgrades" in c)
    assert disable.rstrip().endswith("|| true")


def test_late_commands_report_install_done():
    """装机完成要回呼 /pxe/install-done（带序列号），否则平台不知道装完了。"""
    commands = _autoinstall()["late-commands"]
    assert any("/pxe/install-done" in c for c in commands)
    callback = next(c for c in commands if "install-done" in c)
    assert "X-System-Serial-Number" in callback
    assert "product_serial" in callback
    # 基址必须是客户端可达的控制台地址，不能是 127.0.0.1
    assert "http://192.168.142.1:8787/pxe/install-done" in callback
    # 回呼失败不能拖垮安装
    assert callback.rstrip().endswith("|| true")


def test_late_commands_clean_cdrom_fstab_entry():
    """casper live 安装会把 /cdrom 挂载项带进目标系统 fstab，导致重启时
    systemd 卡在 [FAILED] Failed unmounting cdrom.mount（每个单元卡 90 秒）。
    late-commands 必须把这个挂载点是 /cdrom 的行删掉。"""
    commands = _autoinstall()["late-commands"]
    cleanup = [c for c in commands if "cdrom" in c and "fstab" in c]
    assert cleanup, "late-commands 里没有 /cdrom fstab 清理命令"
    cmd = cleanup[0]
    # 在目标系统里改（in-target），且匹配的是挂载点字段
    assert "curtin in-target" in cmd
    assert "/etc/fstab" in cmd
    # 只删挂载点是 /cdrom 的行，不能把别的行误删
    assert "[[:space:]]/cdrom[[:space:]]" in cmd
    # 失败不能中断安装
    assert cmd.rstrip().endswith("|| true")


def test_late_commands_mask_cdrom_mount_in_live_env():
    """live 环境（装机环境）也要屏蔽 cdrom.mount：casper 把 NFS 解包树挂在
    /cdrom，装机完成后 live 环境关机时卸载它失败会**卡死整个关机流程**
    （2026-11-12 现场：CPU 归零、Tools 心跳超时、只剩一行 FAILED、永不
    重启）。mask 命令必须跑在 live 环境（不带 in-target）。"""
    commands = _autoinstall()["late-commands"]
    mask = [c for c in commands if c.startswith("systemctl mask cdrom.mount")]
    assert mask, "late-commands 里没有 live 环境的 cdrom.mount mask"
    assert mask[0].endswith("|| true")
    # 不能误伤目标系统：mask 是 live 环境的，fstab 清理才是 in-target 的
    assert "in-target" not in mask[0]


def test_reboot_watchdog_defaults_on_and_can_be_disabled():
    """强制重启兜底默认开启：live 环境关机挂死时保证机器一定重启进目标系统。

    兜底必须是**关机事务级 systemd 单元**（WantedBy=shutdown.target），不能是
    late-commands 里的后台进程——systemd 关机先杀进程后卸载文件系统，cdrom
    卸载失败发生在最后一步，后台进程早被杀了（2026-11-12 现场实证：写了
    后台兜底照样卡死）。
    """
    commands = _autoinstall()["late-commands"]
    watchdog = [c for c in commands if "xibmc-reboot-watchdog" in c]
    assert watchdog, "默认应开启强制重启兜底"
    script = watchdog[0]
    # 装在 live 环境（不写进 /target）
    assert "/target" not in script
    # 单元本体 + 被 shutdown.target 拉起
    assert "WantedBy=shutdown.target" in script
    assert "shutdown.target.wants" in script
    # ExecStart 立刻返回（后台跑真看门狗），不能拖住 shutdown.target
    exec_line = next(l.strip() for l in script.splitlines()
                     if l.strip().startswith("ExecStart="))
    assert exec_line.startswith("ExecStart=/bin/sh -c '(sleep 120; reboot -f)")
    assert exec_line.endswith("&'")
    # 关得掉（有的现场要守着控制台看干净关机）
    off = _autoinstall(extra_params={"reboot_watchdog": "off"})["late-commands"]
    assert not [c for c in off if "xibmc-reboot-watchdog" in c]
    """整份 user-data 必须能解析，且 storage.config 是列表。"""
    doc = _autoinstall()
    config = doc["storage"]["config"]
    assert isinstance(config, list) and config
    assert config[0]["type"] == "disk"


# ---------------------------------------------------------- 重启后的引导

def test_desktop_metapackage_moves_to_late_commands():
    """桌面包不能放 packages:——netboot=NFS 下 /target 的 apt 源是
    file:/cdrom（subiquity 的 mirror-selection 只写进探测用的临时 overlay，
    没写进 /target），列了必报 Unable to locate package 退 100。
    改由 late-commands 写显式代理源安装。"""
    ai = _autoinstall(os_id="ubuntu-24.04-desktop")
    packages = ai.get("packages") or []
    assert "ubuntu-desktop" not in packages, "桌面包仍在 packages: 里，装机必败"
    assert "openssh-server" in packages
    # late-commands 里必须有一条从代理装桌面的命令
    install = [c for c in ai["late-commands"]
               if "ubuntu-desktop" in c and "apt-get install" in c]
    assert install, "late-commands 里没有桌面安装命令"
    cmd = install[0]
    # 在目标系统里装（in-target），源指向控制台 apt 代理
    assert "curtin in-target" in cmd
    assert "/apt/" in cmd
    assert "sources.list.d/xibmc-desktop.list" in cmd
    # --no-install-recommends：24.04 的 firefox 是 snap 过渡包且属于
    # Recommends，内网连不上 snap store 会让 dpkg 退 1、整个事务中断
    assert "--no-install-recommends" in cmd


def test_server_config_has_no_desktop_install_step():
    """服务器版不应出现桌面安装命令。"""
    ai = _autoinstall(os_id="ubuntu-24.04")
    assert not [c for c in ai["late-commands"] if "ubuntu-desktop" in c]
    assert ai.get("packages") in (None, [])


class _FakeRequest:
    def __init__(self, host: str, mac: str = "") -> None:
        self.client = type("C", (), {"host": host})()
        self.headers = {}
        self.query_params = {"mac": mac} if mac else {}


def _menu(host: str, mac: str = "") -> str:
    import anyio
    return anyio.run(local_pxe.serve_pxe_menu, _FakeRequest(host, mac)).body.decode()


def _register(mac: str, ip: str, serial: str) -> None:
    storage.upsert_pxe_client(mac, {"ip_address": ip, "group_name": "default",
                                    "install_status": "unknown"})
    storage.upsert_pxe_machine(serial, {"mg_nic_mac": mac, "hostname": "node1",
                                        "os_id": "ubuntu-24.04"})


def test_installed_client_boots_local(temp_db):
    """已装机、无绑定 → 直接交还固件，不再进菜单/安装。"""
    _register("aa:bb:cc:dd:ee:01", "10.1.0.11", "SN-1")
    client_registry.registry().set_status("aa:bb:cc:dd:ee:01", "installed")

    text = _menu("10.1.0.11")
    assert text.startswith("#!ipxe")
    assert "exit 1" in text
    assert "item " not in text          # 不给菜单
    assert "kernel " not in text        # 不进安装


def test_installed_client_with_binding_still_installs(temp_db):
    """显式重新绑了 ISO → 以绑定为准（运维要重装时就该重装）。"""
    _register("aa:bb:cc:dd:ee:02", "10.1.0.12", "SN-2")
    client_registry.registry().set_status("aa:bb:cc:dd:ee:02", "installed")
    client_registry.registry().assign_template("aa:bb:cc:dd:ee:02", _make_template())

    assert "Booting from local disk" not in _menu("10.1.0.12")


def _make_template() -> int:
    return storage.insert_pxe_menu_template({
        "name": "reboot-tpl", "description": "", "is_default": 0,
        "entries_json": '[{"ident":"local","label":"local","group":"",'
                        '"builtin":"local","enabled":true,"order":0}]',
        "global_settings_json": '{"title":"REBOOT-TPL"}',
    })


def test_unknown_client_gets_menu(temp_db):
    """没装过的机器照旧走默认菜单链路。"""
    _make_template()
    storage.set_setting("pxe_local.menu_custom", "")
    assert "Booting from local disk" not in _menu("10.1.0.99")


def test_install_done_clears_assignment(client):
    """装机回调：标记 installed 并清掉绑定，避免重启后重装。"""
    from xibmc.pxe_local import iso_catalog

    mac = "aa:bb:cc:dd:ee:03"
    _register(mac, "10.1.0.13", "SN-3")
    # 造一个可绑定的 ISO 记录
    iso = client.post("/api/pxe-local/isos/import", json={
        "filename": "ubuntu-24.04-live-server-amd64.iso"}).json()
    iso_id = iso.get("id") or iso.get("iso", {}).get("id")
    if iso_id:
        assert client_registry.registry().assign_iso(mac, iso_id)

    res = client.post("/pxe/install-done", headers={"X-System-Serial-Number": "SN-3"},
                      json={"status": "installed"})
    assert res.status_code == 200

    row = client_registry.registry().get(mac)
    assert row["install_status"] == "installed"
    assert row["assigned_iso_id"] is None
    assert row["assigned_template_id"] is None


def test_install_done_failure_keeps_assignment(client):
    """装机失败不回清绑定：失败机器应继续按原绑定重试/重装。"""
    mac = "aa:bb:cc:dd:ee:04"
    _register(mac, "10.1.0.14", "SN-4")
    tpl_id = _make_template()
    client_registry.registry().assign_template(mac, tpl_id)

    res = client.post("/pxe/install-done", headers={"X-System-Serial-Number": "SN-4"},
                      json={"status": "failed", "message": "disk error"})
    assert res.status_code == 200
    row = client_registry.registry().get(mac)
    assert row["install_status"] == "failed"
    assert row["assigned_template_id"] == tpl_id
