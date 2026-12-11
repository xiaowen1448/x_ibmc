"""无人值守配置的对外基址推断。

现场事实：装机完成回呼（autoinstall 的 late-commands / kickstart 的
%post）曾经指向 ``config.HOST``——主机的主网卡地址（这里是 WiFi
192.168.10.178）。PXE 客户端在 192.168.142.0/24 网段，路由不到那个
地址，回呼带着 ``|| true`` 静默失败，控制台永远等不到"已装机"。

修复：兜底优先用 PXE 服务的 media_base_url（监听网卡地址）——客户端
既然能从这儿取到菜单，就一定能访问到它。
"""

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import unattended                          # noqa: E402


def test_default_base_url_prefers_pxe_service(monkeypatch):
    """优先用 PXE 服务的 media_base_url（客户端必然可达）。"""
    monkeypatch.setattr(unattended.config, "HOST", "192.168.10.178")
    monkeypatch.setattr(unattended.config, "PORT", 8787)
    base = unattended._default_base_url("")
    assert base == "http://192.168.142.1:8787"
    assert "192.168.10.178" not in base


def test_default_base_url_falls_back_when_pxe_unavailable(monkeypatch):
    """PXE 配置读不到时按目标 IP 推断（老逻辑）。"""
    from xibmc.pxe_local import service as pxe_service

    def _boom():
        raise RuntimeError("pxe down")

    monkeypatch.setattr(pxe_service, "get_config", _boom)
    monkeypatch.setattr(unattended.config, "PORT", 8787)
    base = unattended._default_base_url("")
    # 回退到 _select_source_ip("")——不断言具体 IP，只要不是 PXE 地址即可
    assert base.startswith("http://")
    assert base != "http://192.168.142.1:8787"


def test_ubuntu_userdata_callback_reachable():
    """下发的 Ubuntu user-data 里，装机回呼必须指向 PXE 服务地址。"""
    import re
    path = _PROJECT_ROOT / "data" / "pxe" / "unattended" / "ubuntu-desktop-user-data"
    if not path.is_file():
        pytest.skip("未生成 ubuntu-desktop-user-data")
    text = path.read_text(encoding="utf-8")
    urls = re.findall(r'https?://[^"\'\s]+/pxe/install-done', text)
    assert urls, "user-data 里没有装机回呼"
    for url in urls:
        assert "192.168.142." in url, f"回呼地址不在 PXE 网段：{url}"
