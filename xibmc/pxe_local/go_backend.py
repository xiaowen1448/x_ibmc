"""Go PXE 引擎后端（``PXEBackend`` 实现）。

把 DHCP/ProxyDHCP、TFTP、HTTP Boot、SMB 这些**网络层**能力交给 Go 的
``netboot`` 二进制（源码见仓库 ``_netboot_ref/``），Python 控制台继续做
「大脑」：ISO 目录、菜单模板、机器档案、无人值守渲染、任务队列。

协作方式：

- **共享数据目录**：Go 的 ``tftp.root`` / ``httpboot.root`` 直接指向
  x_ibmc 的 ``data/pxe/tftpboot`` 与 ``data/pxe/images``。
  Python 把渲染好的 kickstart / autoinstall / iPXE 菜单写进这些目录，
  Go 负责把它们发给客户端——两边不需要 RPC 同步文件内容。
- **管理通道**：进程状态、服务启停、租约/客户端、日志经 Go 的
  ``/api/v1``（只绑 127.0.0.1）读写，见 ``go_client.py``。
- **会话**：首次启动自动 setup 管理员（口令加密存 settings），
  之后复用 cookie；401 时自动重登。

与本地/远程后端的能力差异（前端已按 ``kind`` 区分展示）：

- ``transfers()`` 返回空列表：Go 没有进程内 TFTP 传输明细，
  带宽/速率统计在它的 ``/diagnostics`` 里，粒度不同。
- ``menu_get()`` 读共享目录里的菜单文件，``menu_set()`` 写同一文件，
  语义与本地后端一致（空内容 = 恢复程序生成）。
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from .. import config, storage
from ..crypto import encrypt
from . import go_client, service as local_service
from .go_client import GoPxeClient, GoPxeError
log = logging.getLogger("xibmc.pxe_local.go_backend")

# settings keys
SET_ENABLED = "pxe_local.enabled"
SET_GO_ADMIN_PASSWORD = go_client.SET_GO_ADMIN_PASSWORD
SET_GO_PID = "pxe_local.go_pid"

# 菜单文件：Go 的 TFTP 根下的标准 iPXE 链载入口。
# 客户端固件先 TFTP 取 undionly.kpxe / ipxe.efi，再由 iPXE 用 HTTP 取这个文件。
MENU_RELATIVE_PATH = "menu.ipxe"

_BACKEND_LABEL = "Go 引擎（netboot：DHCP/ProxyDHCP + TFTP + HTTP Boot + SMB）"


def _as_str_list(value: Any) -> list[str]:
    """settings 里的 dns 可能是列表，也可能是逗号分隔字符串，统一成列表。"""
    if isinstance(value, (list, tuple, set)):
        items = [str(v) for v in value]
    else:
        items = str(value or "").split(",")
    return [item.strip() for item in items if item and item.strip()]


def _menu_file() -> Path:
    return local_service.TFTP_ROOT / MENU_RELATIVE_PATH


def _decode_password(stored: str) -> str:
    """settings 里存的是加密串，取出来时要还原成明文供 login 使用。"""
    if not stored:
        return ""
    try:
        from ..crypto import decrypt

        return decrypt(stored)
    except Exception:  # noqa: BLE001 - 解密失败按未设置处理，触发重新 setup
        log.warning("Go 引擎管理员口令解密失败，改用推导口令")
        return ""


def _derived_password() -> str:
    """由 ``XIBMC_SECRET`` 推导 Go 引擎管理员口令。

    为什么不随机生成再落库：随机口令在「settings 丢失 / 控制台重装 /
    Go 数据目录被替换」时会进入死锁——Go 说已 setup，本地却没有口令，
    使用者只能手工删数据目录。改成从项目密钥确定性推导后，任意一边重置
    都能自动对上，无需人工介入。管理端只绑 127.0.0.1，外部不可达。
    """
    raw = f"xibmc-go-pxe-admin|{config.SECRET_KEY}".encode()
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")

class GoPXEBackend:
    """托管 netboot 子进程的 PXE 后端。"""

    kind = "go"

    def __init__(self, client: GoPxeClient | None = None) -> None:
        self._client = client or go_client.client()
        self._proc: subprocess.Popen | None = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # 进程托管
    # ------------------------------------------------------------------

    @property
    def binary(self) -> Path:
        return config.GO_PXE_BIN

    def binary_ready(self) -> bool:
        return self.binary.exists()

    def _spawn(self) -> subprocess.Popen:
        if not self.binary_ready():
            raise GoPxeError(
                f"Go PXE 引擎二进制不存在：{self.binary}；"
                "请先执行 python tools_pxe/build_netboot.py 构建"
            )
        config.GO_PXE_DATA_DIR.mkdir(parents=True, exist_ok=True)
        local_service.ensure_dirs()
        cmd = [
            str(self.binary),
            "--data-dir",
            str(config.GO_PXE_DATA_DIR),
            "--host",
            config.GO_PXE_HOST,
            "--port",
            str(config.GO_PXE_PORT),
            "--no-browser",
        ]
        # Windows 下不弹控制台窗口
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        log.info("启动 Go PXE 引擎：%s", " ".join(cmd))
        return subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )

    def _wait_ready(self, timeout: float | None = None) -> None:
        """轮询 /setup/status 直到管理端可响应。"""
        deadline = time.monotonic() + (timeout or config.GO_PXE_START_TIMEOUT)
        last = ""
        while time.monotonic() < deadline:
            proc = self._proc
            if proc is not None and proc.poll() is not None:
                raise GoPxeError(f"Go PXE 引擎进程已退出（code={proc.returncode}）")
            try:
                self._client.setup_status()
                return
            except GoPxeError as exc:
                last = str(exc)
                time.sleep(0.4)
        raise GoPxeError(f"Go PXE 引擎在 {timeout or config.GO_PXE_START_TIMEOUT}s 内未就绪：{last}")

    def _ensure_session(self) -> None:
        """确保已登录；首次自动 setup 管理员。

        口令优先用 settings 里的覆盖值，否则用 ``XIBMC_SECRET`` 推导值
        （见 ``_derived_password``），保证 Go 数据目录或 settings 任意一边
        丢失都能自动恢复，不会把使用者锁在门外。
        """
        if self._client.logged_in:
            return
        override = _decode_password(storage.get_setting(SET_GO_ADMIN_PASSWORD, ""))
        password = override or _derived_password()
        status = self._client.setup_status()
        # netboot 正常返回 {"has_user": bool}；探测失败时按"未 setup"处理
        has_user = bool(status.get("has_user", True))
        if not has_user:
            try:
                self._client.setup("admin", password)
                log.info("Go PXE 引擎管理员已初始化")
            except GoPxeError as exc:
                raise GoPxeError(f"初始化 Go 引擎管理员失败：{exc}") from None
        try:
            self._client.login("admin", password)
        except GoPxeError:
            if not override or override == password:
                raise
            # 使用者在 Go 面板改过口令：用覆盖值再试一次
            self._client.login("admin", override)

    def _record_pid(self, pid: int | None) -> None:
        if pid is None:
            storage.set_setting(SET_GO_PID, "")
        else:
            storage.set_setting(SET_GO_PID, str(pid))

    def _stored_pid(self) -> int | None:
        raw = storage.get_setting(SET_GO_PID, "")
        try:
            return int(raw) if raw else None
        except ValueError:
            return None

    def _kill_stale(self) -> None:
        """清掉上一次运行留下的 netboot 进程（控制台重启后接管）。"""
        pid = self._stored_pid()
        if not pid or pid <= 0:
            return
        if pid == os.getpid():
            return
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            # 进程已不存在（最常见）或不属于本用户
            self._record_pid(None)
            return
        for _ in range(25):
            try:
                os.kill(pid, 0)
            except OSError:
                break
            time.sleep(0.2)
        else:
            try:
                os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
            except OSError:
                pass
        self._record_pid(None)

    # ------------------------------------------------------------------
    # 配置同步：把 x_ibmc 的目录与网络参数下发给 Go
    # ------------------------------------------------------------------

    def _go_config(self) -> dict[str, Any]:
        """期望下发给 Go 的配置（与本地后端同一份 settings 派生）。"""
        cfg = local_service.get_config()
        mode = str(cfg.get("mode") or "proxy").lower()
        dhcp_port = 4011 if mode == "proxy" else int(cfg.get("dhcp_port") or 67)
        return {
            "server": {
                "listen_ip": cfg.get("nic_ip") or "",
                "advertise_ip": cfg.get("nic_ip") or "",
            },
            "dhcp": {
                "enabled": True,
                "mode": mode,
                "pool_start": cfg.get("pool_start") or "",
                "pool_end": cfg.get("pool_end") or "",
                "subnet_mask": cfg.get("subnet_mask") or "",
                "router": cfg.get("router") or "",
                "dns": _as_str_list(cfg.get("dns_servers")),
                "lease_time_seconds": int(cfg.get("lease_seconds") or 43200),
                # Option 43 与 Python 引擎保持同一份设置：默认 off（dnsmasq 行为），
                # 实测两种已知写法都会让联想 UEFI PXE 栈丢弃 OFFER。
                "option43": str(cfg.get("dhcp_opt43") or "off").strip().lower(),
            },
            "tftp": {
                "enabled": True,
                "root": str(local_service.TFTP_ROOT),
            },
            "httpboot": {
                "enabled": True,
                "addr": f"{config.GO_PXE_HOST}:{config.GO_PXE_HTTP_PORT}",
                "root": str(local_service.IMAGES_ROOT),
                "directory_listing": False,
                "range_requests": True,
            },
            "smb": {
                "enabled": False,
                "root": str(local_service.IMAGES_ROOT),
            },
            "boot_files": self._boot_files_config(),
        }

    def _boot_files_config(self) -> dict[str, str]:
        """从本地引导文件探测结果映射到 Go 的 boot_files 字段。"""
        mapping = {
            "bios": "bios",
            "efi64": "uefi_x64",
            "efi32": "uefi_ia32",
            "efiarm64": "uefi_arm64",
            "efiarm32": "uefi_arm32",
        }
        out: dict[str, str] = {}
        try:
            from . import bootfiles

            # 用 TFTP 根目录的实时探测结果：这里原来调的是并不存在的
            # bootfiles.detect()，异常被 except 吞掉后 detected 恒为 {}，
            # Go 侧永远收不到 boot_files，只能用它自己的默认文件名
            # （ipxe-x86_64.efi / undionly.kpxe）。共享目录里放的若是
            # ipxe.efi / snponly.efi，客户端就会拿到一个不存在的引导文件。
            detected = bootfiles.resolve_boot_files(
                local_service.TFTP_ROOT) or {}
        except Exception:  # noqa: BLE001 - 探测失败不影响配置下发
            detected = {}
        for arch, field in mapping.items():
            name = detected.get(arch)
            if name:
                out[field] = name
        return out

    def sync_config(self) -> dict[str, Any]:
        """把 x_ibmc 的 PXE 配置推送给 Go（需已登录）。"""
        desired = self._go_config()
        current = self._client.get_config()
        merged = _merge_settings(current, desired)
        result = self._client.save_config(merged)
        log.info("Go PXE 引擎配置已同步（mode=%s）", desired["dhcp"]["mode"])
        return result

    # ------------------------------------------------------------------
    # PXEBackend Protocol
    # ------------------------------------------------------------------

    def config(self) -> dict[str, Any]:
        cfg = local_service.get_config()
        cfg["menu_custom"] = storage.get_setting(local_service.SET_MENU_CUSTOM, "")
        cfg["engine"] = "go"
        cfg["go"] = {
            "binary": str(self.binary),
            "binary_ready": self.binary_ready(),
            "admin_url": f"http://{config.GO_PXE_HOST}:{config.GO_PXE_PORT}",
            "httpboot_addr": f"{config.GO_PXE_HOST}:{config.GO_PXE_HTTP_PORT}",
            "data_dir": str(config.GO_PXE_DATA_DIR),
        }
        return cfg

    def status(self) -> dict[str, Any]:
        running = self.running
        data: dict[str, Any] = {
            "kind": self.kind,
            "running": running,
            "engine": "go",
            "binary_ready": self.binary_ready(),
            "admin_url": f"http://{config.GO_PXE_HOST}:{config.GO_PXE_PORT}",
            "httpboot_addr": f"{config.GO_PXE_HOST}:{config.GO_PXE_HTTP_PORT}",
        }
        if not running:
            return data
        try:
            self._ensure_session()
            data["services"] = (self._client.status() or {}).get("services", {})
            data["go_config"] = self._client.get_config()
        except GoPxeError as exc:
            data["error"] = str(exc)
        return data

    @property
    def running(self) -> bool:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            return True
        # 进程句柄不在（控制台重启过）：按 PID 探活
        pid = self._stored_pid()
        if not pid or pid == os.getpid():
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self.running:
                return {"ok": True, "message": "Go PXE 引擎已在运行"}
            self._kill_stale()
            self._proc = self._spawn()
            self._wait_ready()
            self._record_pid(self._proc.pid)
            self._ensure_session()
            self.sync_config()
            result = self._client.start_services()
            ok = result.get("ok", True) if isinstance(result, dict) else True
            return {
                "ok": bool(ok),
                "message": "Go PXE 引擎已启动（DHCP/TFTP/HTTP Boot）",
                "services": result,
            }

    def stop(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            message = "Go PXE 引擎已停止"
            ok = True
            if proc is not None and proc.poll() is None:
                try:
                    self._ensure_session()
                    self._client.stop_services()
                except GoPxeError as exc:
                    ok = False
                    message = f"服务停止请求失败：{exc}"
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            else:
                self._kill_stale()
            self._proc = None
            self._record_pid(None)
            self._client.logout()
            return {"ok": ok, "message": message}

    def restart(self) -> dict[str, Any]:
        self.stop()
        return self.start()

    def logs(self, limit: int = 100) -> list[dict[str, Any]]:
        if not self.running:
            return []
        try:
            self._ensure_session()
            data = self._client.logs(limit)
        except GoPxeError as exc:
            log.warning("读取 Go PXE 引擎日志失败：%s", exc)
            return []
        out: list[dict[str, Any]] = []
        # netboot 的 /logs 返回 {logs:[{time,level,source,message}]}
        items = (
            data
            if isinstance(data, list)
            else (data.get("logs") or data.get("items") or [])
        )
        for item in items:
            if isinstance(item, dict):
                source = str(item.get("source") or "")
                message = str(item.get("message") or item.get("msg") or "")
                out.append(
                    {
                        "time": 0.0,
                        "level": str(item.get("level") or "info"),
                        "message": f"[{source}] {message}" if source else message,
                    }
                )
            else:
                out.append({"time": 0.0, "level": "info", "message": str(item)})
        return out[-max(1, int(limit or 100)) :]

    def menu_get(self) -> dict[str, Any]:
        """读共享目录里的 iPXE 菜单。"""
        path = _menu_file()
        custom = storage.get_setting(local_service.SET_MENU_CUSTOM, "")
        if custom.strip():
            return {
                "ok": True,
                "menu": custom,
                "source": "go-custom",
                "path": str(path),
            }
        if path.exists():
            return {
                "ok": True,
                "menu": path.read_text(encoding="utf-8", errors="replace"),
                "source": "go-file",
                "path": str(path),
            }
        return {"ok": True, "menu": "", "source": "go-missing", "path": str(path)}

    def menu_set(self, content: str) -> dict[str, Any]:
        """写自定义菜单到共享目录；空内容 = 恢复程序生成。

        Go 只负责把 TFTP 根下的 ``menu.ipxe`` 发出去，所以「恢复默认」不是删文件，
        而是把本地渲染器生成的菜单重新落盘——否则客户端会拿到 404。
        """
        storage.set_setting(local_service.SET_MENU_CUSTOM, content or "")
        path = _menu_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        if (content or "").strip():
            path.write_text(content, encoding="utf-8")
            return {"ok": True, "message": "自定义菜单已保存（Go 引擎将直接分发该文件）"}
        try:
            default, _ = local_service.local_manager().render_menu()
        except Exception as exc:  # noqa: BLE001 - 渲染失败时保留原文件
            log.warning("生成默认菜单失败：%s", exc)
            default = ""
        if default.strip():
            path.write_text(default, encoding="utf-8")
            return {"ok": True, "message": "已恢复程序生成的默认菜单并写入共享目录"}
        return {"ok": True, "message": "已恢复默认（无生成内容，共享目录菜单文件保持不变）"}

    def leases(self) -> list[dict[str, Any]]:
        """Go 侧客户端注册表 → 统一租约结构。"""
        if not self.running:
            return []
        try:
            self._ensure_session()
            data = self._client.list_clients()
        except GoPxeError as exc:
            log.warning("读取 Go PXE 客户端失败：%s", exc)
            return []
        out: list[dict[str, Any]] = []
        # netboot 的 /clients 直接返回数组；个别版本会包在 {clients:[]} 里
        items = data if isinstance(data, list) else (data.get("clients") or data.get("items") or [])
        for item in items:
            if not isinstance(item, dict):
                continue
            out.append(
                {
                    "mac": str(item.get("mac") or ""),
                    "ip": str(item.get("ip") or item.get("observed_ip") or ""),
                    "hostname": str(item.get("name") or item.get("hostname") or ""),
                    "arch": str(item.get("firmware") or ""),
                    # Go 侧「静态绑定」= 手工建档的客户端
                    "is_static": str(item.get("mac") or "").upper()
                    not in ("", str(item.get("observed_mac") or "").upper()),
                    "expires": "",
                    "seen_at": str(item.get("updated_at") or ""),
                }
            )
        return out

    def transfers(self) -> list[dict[str, Any]]:
        # Go 引擎没有进程内 TFTP 传输明细；带宽统计在 /diagnostics，粒度不同。
        return []

    def describe(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "label": _BACKEND_LABEL,
            "running": self.running,
            "binary": str(self.binary),
            "binary_ready": self.binary_ready(),
        }

    # ---- 本地专属成员的 Go 等价物 ----
    # local_pxe.py 有若干端点直接读 manager().tftp / .lease，或调 _log()；
    # Go 后端没有这些进程内对象，给出安全空值让端点降级而不是 500。

    @property
    def tftp(self):
        return None

    @property
    def dhcp(self):
        return None

    @property
    def lease(self):
        return None

    def _log(self, level: str, message: str) -> None:
        getattr(
            log,
            level if level in ("info", "warning", "error", "debug") else "info",
        )("[go] %s", message)

    def reload_boot_files(self) -> None:
        self._log("info", "Go 引擎的引导文件下发表由配置驱动，已随 sync_config 生效")

    def render_menu(self, client_ip: str = "") -> tuple[str, str]:
        data = self.menu_get()
        return data.get("menu", ""), data.get("source", "go")

    def render_menu_with(self, custom: str = "", client_ip: str = "") -> tuple[str, str]:
        if (custom or "").strip():
            return custom, "go-custom"
        return self.render_menu(client_ip)


def _merge_settings(current: dict[str, Any], desired: dict[str, Any]) -> dict[str, Any]:
    """把期望配置合并进 Go 现有配置。

    Go 的 ``PUT /config`` 收完整 ``ServiceSettings``；这里只覆盖我们关心的
    分节，其余（netboot_xyz、max_upload_bytes 等）保持原样，避免清掉使用者在
    Go 管理端手工调过的选项。
    """
    merged = dict(current or {})
    for section, values in desired.items():
        base = merged.get(section)
        if isinstance(base, dict) and isinstance(values, dict):
            base.update(values)
        else:
            merged[section] = values
    return merged


_go_backend: GoPXEBackend | None = None


def go_backend() -> GoPXEBackend:
    global _go_backend
    if _go_backend is None:
        _go_backend = GoPXEBackend()
    return _go_backend


def go_binary_path() -> Path:
    """供构建脚本/诊断使用的二进制路径。"""
    return config.GO_PXE_BIN


def which_go() -> str | None:
    return shutil.which("go")
