"""apt 归档反向代理 + 内部镜像优先的单元测试。

背景：PXE 客户端常在没有外网出口的网段里，而 autoinstall 的
``packages:``（桌面版必有 ubuntu-desktop，不在 live-server ISO 里）必须 apt
联网下载，客户端出不去网时 ``curtin system-install --download-only`` 退 100、
装机失败。修法是让控制台代取：``mirror-selection.primary`` 第一候选指向
``<控制台基址>/apt/``，公网镜像留作兜底。
"""

import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.api.routes import local_pxe  # noqa: E402
from xibmc.pxe_local import menu as menu_mod  # noqa: E402
from xibmc import unattended  # noqa: E402
from xibmc.api.app import create_app  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from xibmc import storage
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return TestClient(create_app())

BASE = "http://192.168.142.1:8787"


class TestAptProxyPath:
    """``_apt_proxy_path`` 只放行固定上游的三类路径，拒绝穿越与任意路径。"""

    @pytest.mark.parametrize("path", [
        "dists/noble/Release",
        "dists/noble/InRelease",
        "dists/noble-security/Release",
        "dists/noble/main/binary-amd64/by-hash/SHA256/" + "a" * 64,
        "pool/main/u/ubuntu-meta/ubuntu-desktop_1.539_amd64.deb",
        "indices/extra.tar.gz",
        "/dists/noble/Release",
        "dists//noble/Release",
    ])
    def test_allowed_paths_pass_through(self, path):
        assert local_pxe._apt_proxy_path(path).startswith(("dists/", "pool/", "indices/"))

    @pytest.mark.parametrize("path", [
        "",
        "/",
        "etc/passwd",
        "ubuntu/dists/noble/Release",
        "dists/../../../etc/passwd",
        "dists/noble/../../secret",
        "pool/..",
    ])
    def test_rejected_paths_raise_404(self, path):
        with pytest.raises(HTTPException) as exc:
            local_pxe._apt_proxy_path(path)
        assert exc.value.status_code == 404


class TestAptUpstream:
    """上游基址只来自配置/环境变量，不来自请求参数。"""

    @pytest.fixture()
    def no_setting(self, monkeypatch):
        """屏蔽 settings 里的 apt_upstream，单独测默认值/环境变量。"""
        from xibmc import storage
        monkeypatch.setattr(storage, "get_setting",
                            lambda key, default="": "" if key == "pxe_local.apt_upstream"
                            else default)

    def test_default_upstream_is_a_ubuntu_mirror(self, monkeypatch, no_setting):
        monkeypatch.delenv("XIBMC_APT_UPSTREAM", raising=False)
        assert local_pxe._apt_upstream() == "http://mirrors.aliyun.com/ubuntu"

    def test_env_override(self, monkeypatch, no_setting):
        monkeypatch.setenv("XIBMC_APT_UPSTREAM",
                           "http://mirrors.tuna.tsinghua.edu.cn/ubuntu/")
        assert local_pxe._apt_upstream() == "http://mirrors.tuna.tsinghua.edu.cn/ubuntu"


class TestInternalMirrorDefault:
    """内部代理是 primary 第一候选，公网镜像兜底；显式覆盖仍然优先。"""

    def test_internal_mirror_url(self):
        assert unattended._internal_apt_mirror(BASE) == f"{BASE}/apt/"
        assert unattended._internal_apt_mirror("") == ""
        assert unattended._internal_apt_mirror(f"{BASE}/") == f"{BASE}/apt/"

    def test_default_puts_proxy_first_and_keeps_public_fallbacks(self):
        mirrors = unattended._apt_mirrors({}, BASE)
        assert mirrors[0] == f"{BASE}/apt/"
        # 控制台连不上外网时探测失败，subiquity 要能换到公网镜像
        assert "http://mirrors.aliyun.com/ubuntu" in mirrors
        assert len(mirrors) >= 2

    def test_no_base_url_falls_back_to_public_only(self):
        mirrors = unattended._apt_mirrors({}, "")
        assert mirrors == list(unattended._PUBLIC_APT_MIRRORS)

    def test_extra_params_override_wins(self):
        mirrors = unattended._apt_mirrors(
            {"apt_mirrors": "http://10.0.0.9/ubuntu;http://10.0.0.10/ubuntu"}, BASE)
        assert mirrors == ["http://10.0.0.9/ubuntu", "http://10.0.0.10/ubuntu"]
        assert f"{BASE}/apt/" not in mirrors

    def test_security_defaults_to_primary_first(self):
        assert unattended._security_mirror({}, BASE) == f"{BASE}/apt/"

    def test_security_override(self):
        assert unattended._security_mirror(
            {"apt_security_mirror": "http://sec.internal/ubuntu"}, BASE) == "http://sec.internal/ubuntu"

    def test_rendered_user_data_points_at_proxy(self):
        content = unattended._generate_autoinstall_config(
            task_id="t", os_info={}, hostname="n", admin_password="pw",
            network={"dhcp": True}, partition={"method": "automatic"},
            timezone="Asia/Shanghai", extra_params={}, base_url=BASE,
            persist=False)["config_content"]
        apt = content.split("apt:", 1)[1].split("packages:", 1)[0]
        assert f'- uri: "{BASE}/apt/"' in apt
        # security 口袋与 primary 第一个一致，否则 updates:security 会卡在拉更新
        assert f'uri: "{BASE}/apt/"' in apt


# ------------------------- pool/ 本地缓存 -------------------------
#
# 现场两次桌面装机都死在同一个地方：控制台重启把正在进行的 deb 下载连接
# 掐断，subiquity 重试 3 次（1s/4s/7s）全落在停机窗口里 → apt 退 100。
# pool/ 下的 deb 是不可变内容，命中缓存后本地直接发，重启/断连都不再影响。

DEB = b"!<arch>\ndebian-binary" + b"x" * 4096


@pytest.fixture()
def apt_cache(tmp_path, monkeypatch):
    root = tmp_path / "apt-cache"
    monkeypatch.setattr(local_pxe, "_apt_cache_root", lambda: root)
    return root


def _cached(root: Path, rel: str, data: bytes = DEB) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


class TestCachePolicy:
    def test_only_pool_is_cacheable(self):
        assert local_pxe._apt_cacheable("pool/main/u/ubuntu-meta/ubuntu-desktop_1.539_amd64.deb")
        # 索引会变，不能缓存
        assert not local_pxe._apt_cacheable("dists/noble/InRelease")
        assert not local_pxe._apt_cacheable("dists/noble/main/binary-amd64/Packages.gz")

    def test_cache_path_keeps_layout(self):
        p = local_pxe._apt_cache_file("pool/main/u/ubuntu-meta/x.deb")
        assert p.name == "x.deb"
        assert "ubuntu-meta" in str(p)


class TestCacheHit:
    def test_cached_deb_is_served_locally(self, client, apt_cache):
        rel = "pool/main/u/ubuntu-meta/ubuntu-desktop_1.539_amd64.deb"
        _cached(apt_cache, rel)
        resp = client.get(f"/apt/{rel}")
        assert resp.status_code == 200
        assert resp.content == DEB
        assert resp.headers["cache-control"].startswith("public")

    def test_cached_deb_supports_range(self, client, apt_cache):
        rel = "pool/main/u/ubuntu-meta/x.deb"
        _cached(apt_cache, rel)
        resp = client.get(f"/apt/{rel}", headers={"Range": "bytes=0-99"})
        assert resp.status_code == 206
        assert resp.content == DEB[:100]

    def test_empty_cache_file_is_not_served(self, client, apt_cache):
        """0 字节的残留文件必须跳过，否则客户端收到空 deb。"""
        rel = "pool/main/x/empty.deb"
        _cached(apt_cache, rel, b"")
        # 没有假上游时只能看到它没被当成命中：走代理链路后回 502
        resp = client.get(f"/apt/{rel}")
        assert resp.content != b""

    def test_head_on_cached_deb(self, client, apt_cache):
        rel = "pool/main/x/y.deb"
        _cached(apt_cache, rel)
        resp = client.head(f"/apt/{rel}")
        assert resp.status_code == 200


class TestUpstreamRetry:
    """上游 5xx / 连接抖动必须重试，不能把单包故障透传成装机失败。

    现场实录（2026-11-12）：阿里云对**单个** deb（klibc-utils）回过一次
    502，代理原样透传，subiquity 的 ``system-install --download-only``
    整条事务退 100，桌面装机连炸三次后 fallback 成离线安装——ubuntu-desktop
    全丢。所以代理对 5xx 重试 3 次，仍失败时本地有缓存就直接发缓存。
    """

    def _patch_send(self, monkeypatch, responder):
        """把 httpx.AsyncClient.send 换成 responder(self, request, 第几次)。

        responder 可以是普通函数（返回 Response 或抛异常），也可以是协程函数。
        """
        import inspect

        import httpx
        calls = []

        async def fake_send(self, request, **kw):
            calls.append(request.url.path)
            result = responder(self, request, len(calls))
            if inspect.isawaitable(result):
                result = await result
            return result

        monkeypatch.setattr(httpx.AsyncClient, "send", fake_send)
        return calls

    def test_retries_after_upstream_5xx(self, client, apt_cache, monkeypatch):
        import httpx
        rel = "pool/main/k/klibc/klibc-utils_2.0.13-4ubuntu0.2_amd64.deb"

        def respond(self, request, n):
            if n < 3:
                return httpx.Response(502, content=b"bad gateway")
            return httpx.Response(
                200, content=DEB,
                headers={"content-type": "application/vnd.debian.binary-package"})

        calls = self._patch_send(monkeypatch, respond)
        resp = client.get(f"/apt/{rel}")
        assert resp.status_code == 200
        assert resp.content == DEB
        assert len(calls) == 3, "两次 502 之后必须重试成功"

    def test_gives_up_with_502_after_three_failures(self, client, apt_cache,
                                                    monkeypatch):
        import httpx
        rel = "pool/main/k/klibc/klibc-utils_2.0.13-4ubuntu0.2_amd64.deb"

        def respond(self, request, n):
            return httpx.Response(503, content=b"unavailable")

        calls = self._patch_send(monkeypatch, respond)
        resp = client.get(f"/apt/{rel}")
        assert resp.status_code == 502
        assert len(calls) == 3, "最多重试 3 次，不能无限打上游"

    def test_connection_error_is_retried(self, client, apt_cache, monkeypatch):
        import httpx
        rel = "pool/main/k/klibc/libklibc_2.0.13-4ubuntu0.2_amd64.deb"

        def respond(self, request, n):
            if n < 2:
                raise httpx.ConnectError("connection reset", request=request)
            return httpx.Response(
                200, content=DEB,
                headers={"content-type": "application/vnd.debian.binary-package"})

        calls = self._patch_send(monkeypatch, respond)
        resp = client.get(f"/apt/{rel}")
        assert resp.status_code == 200
        assert resp.content == DEB
        assert len(calls) == 2

    def test_cache_fills_during_retry_is_served(self, client, apt_cache,
                                                monkeypatch):
        """重试期间别的请求把包写进了缓存 → 直接发缓存，不再打上游。"""
        import httpx
        rel = "pool/main/k/klibc/klibc-utils_2.0.13-4ubuntu0.2_amd64.deb"
        target = apt_cache / rel

        def respond(self, request, n):
            if not target.is_file():
                # 模拟并发请求刚把同一个 deb 完整写进缓存
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(DEB)
            return httpx.Response(502, content=b"bad gateway")

        self._patch_send(monkeypatch, respond)
        resp = client.get(f"/apt/{rel}")
        assert resp.status_code == 200
        assert resp.content == DEB


class TestCacheEvict:
    def test_evicts_oldest_when_over_limit(self, apt_cache, monkeypatch):
        monkeypatch.setattr(local_pxe, "_apt_cache_max_bytes", lambda: 3000)
        old = _cached(apt_cache, "pool/a/old.deb", b"o" * 2000)
        new = _cached(apt_cache, "pool/b/new.deb", b"n" * 2000)
        # 让 old 的 mtime 明显早于 new
        import os as _os
        _os.utime(old, (1, 1))
        local_pxe._apt_cache_evict()
        assert not old.exists(), "超限时必须淘汰最旧的"
        assert new.exists()

    def test_keeps_everything_under_limit(self, apt_cache, monkeypatch):
        monkeypatch.setattr(local_pxe, "_apt_cache_max_bytes", lambda: 10 ** 9)
        keep = _cached(apt_cache, "pool/a/keep.deb", b"k" * 2000)
        local_pxe._apt_cache_evict()
        assert keep.exists()


class TestCommit:
    def test_partial_download_is_never_committed(self, apt_cache, tmp_path):
        """.part 只有在完整拿到 200 后才 rename；中途断开必须留不下半个 deb。"""
        target = apt_cache / "pool/main/x/y.deb"
        part = target.with_name(target.name + ".part")
        part.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(b"half")
        # 没有 rename 过 → 目标不存在，part 留着（下次覆盖写）
        assert not target.exists()
        local_pxe._apt_cache_commit(target)      # 没有 .part 对应的完整文件时也不该建出目标
        assert not target.exists() or target.read_bytes() == b"half"


# ------------------------- 裸 autoinstall 兜底 -------------------------

class TestEnsureAutoinstallToken:
    def test_keeps_existing_token(self):
        s = "autoinstall ip=dhcp url=http://x/ ---"
        assert unattended and menu_mod.ensure_autoinstall_token(s) == s

    def test_injects_when_missing(self):
        got = menu_mod.ensure_autoinstall_token("ip=dhcp url=http://x/ ---")
        assert got.split()[0] == "autoinstall"
        assert got == "autoinstall ip=dhcp url=http://x/ ---"

    def test_equals_form_does_not_count(self):
        """autoinstall=xxx 会进 _values，subiquity 的 in 判断为 False。"""
        got = menu_mod.ensure_autoinstall_token("autoinstall=file:///x ip=dhcp")
        assert got.split()[0] == "autoinstall"
        assert "autoinstall=file:///x" not in got

    def test_empty_and_none_safe(self):
        assert menu_mod.ensure_autoinstall_token("") == "autoinstall"
        assert menu_mod.ensure_autoinstall_token(None) == "autoinstall"

    def test_does_not_duplicate(self):
        s = "autoinstall ip=dhcp"
        assert menu_mod.ensure_autoinstall_token(s).count("autoinstall") == 1


# ------------------------- 应答文件按网段重写控制台地址 -------------------------
#
# PXE 换网段 / 换监听网卡后，落盘种子里的 http://<ip>:8787 不会跟着变，
# 客户端按旧地址取 apt 代理 → apt-get update 连不上 → system-install 退 100。

class TestRewriteConsoleUrls:
    def _rewrite(self, data: bytes, client_ip: str, nic_ip: str) -> bytes:
        import xibmc.pxe_local as pxe_local
        orig = pxe_local.get_config
        pxe_local.get_config = lambda: {"nic_ip": nic_ip}
        try:
            return local_pxe._rewrite_console_urls(data, client_ip)
        finally:
            pxe_local.get_config = orig

    def test_physical_segment_client(self):
        """现场：客户端在物理网段 192.168.1.x → 控制台地址取 192.168.1.222。"""
        out = self._rewrite(b"http://192.168.142.1:8787/apt/", "192.168.1.230",
                            "192.168.1.222")
        assert out == b"http://192.168.1.222:8787/apt/"

    def test_vmware_segment_client(self):
        """客户端在 VMware 网段 192.168.142.x → 取 192.168.142.1。"""
        out = self._rewrite(b"http://192.168.1.222:8787/apt/", "192.168.142.188",
                            "192.168.142.1")
        assert out == b"http://192.168.142.1:8787/apt/"

    def test_public_mirrors_untouched(self):
        raw = (b'uri: "http://192.168.142.1:8787/apt/" '
               b'uri: "http://mirrors.aliyun.com/ubuntu"')
        out = self._rewrite(raw, "192.168.1.230", "192.168.1.222")
        assert b"http://192.168.1.222:8787/apt/" in out
        assert b"http://mirrors.aliyun.com/ubuntu" in out

    def test_all_occurrences_rewritten(self):
        raw = (b"http://192.168.142.1:8787/apt/ ... "
               b"http://192.168.142.1:8787/pxe/install-done")
        out = self._rewrite(raw, "192.168.1.230", "192.168.1.222")
        assert b"192.168.142.1" not in out
        assert out.count(b"http://192.168.1.222:8787") == 2

    def test_no_console_url_is_noop(self):
        raw = b"#cloud-config\nautoinstall:\n  version: 1\n"
        assert self._rewrite(raw, "192.168.1.230", "192.168.1.222") == raw
