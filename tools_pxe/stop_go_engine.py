"""停止 Go PXE 引擎（netboot）子进程。

为什么需要单独的停止脚本：``netboot`` 是 Python 控制台拉起的**子进程**，
Python 被 ``taskkill /F`` 强杀时不会走到 ``GoPXEBackend.stop()``，
netboot 会变成孤儿进程继续占着 67/4011/69/8788 端口，
导致下次启动「端口占用」且界面显示已停止。

停止顺序（尽量优雅）：
1. 读 settings 里的 ``pxe_local.go_pid``，先 SIGTERM/CTRL，等 8 秒；
2. 仍未退出则强杀；
3. PID 丢失时（settings 被清）按二进制路径用 psutil 反查，避免误杀同名进程。

用法::

    python tools_pxe/stop_go_engine.py           # 停止
    python tools_pxe/stop_go_engine.py --status  # 只查看是否在运行
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from xibmc import config, storage  # noqa: E402

try:
    import psutil
except ImportError:  # pragma: no cover - psutil 是 requirements 里的依赖
    psutil = None


SET_GO_PID = "pxe_local.go_pid"


def _stored_pids() -> list[int]:
    raw = storage.get_setting(SET_GO_PID, "")
    pids: list[int] = []
    for chunk in str(raw).replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            pid = int(chunk)
        except ValueError:
            continue
        if pid > 0 and pid != os.getpid():
            pids.append(pid)
    return pids


def _pids_by_binary() -> list[int]:
    """按二进制路径反查进程（settings 丢失时的兜底）。"""
    if psutil is None:
        return []
    target = str(config.GO_PXE_BIN.resolve()) if config.GO_PXE_BIN.exists() else ""
    if not target:
        return []
    found: list[int] = []
    for proc in psutil.process_iter(["pid", "exe"]):
        try:
            exe = proc.info.get("exe") or ""
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if exe and Path(exe).resolve() == Path(target):
            found.append(proc.info["pid"])
    return found


def _alive(pid: int) -> bool:
    if psutil is not None:
        try:
            return psutil.pid_exists(pid)
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _terminate(pid: int) -> None:
    if psutil is not None:
        try:
            proc = psutil.Process(pid)
            proc.terminate()
            return
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    os.kill(pid, getattr(signal, "SIGTERM", signal.SIGTERM))


def _kill(pid: int) -> None:
    if psutil is not None:
        try:
            proc = psutil.Process(pid)
            proc.kill()
            return
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))


def stop(wait_seconds: float = 8.0) -> int:
    pids = _stored_pids()
    source = "settings"
    if not pids:
        pids = _pids_by_binary()
        source = "binary"

    if not pids:
        print("[OK] Go PXE 引擎未在运行")
        storage.set_setting(SET_GO_PID, "")
        return 0

    print(f"[..] 发现 {len(pids)} 个 Go PXE 引擎进程（来源：{source}）：{pids}")
    for pid in pids:
        if _alive(pid):
            try:
                _terminate(pid)
            except OSError as exc:
                print(f"[WARN] 结束 PID {pid} 失败：{exc}")

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if not any(_alive(pid) for pid in pids):
            break
        time.sleep(0.3)

    forced = [pid for pid in pids if _alive(pid)]
    for pid in forced:
        print(f"[..] PID {pid} 未响应，强制结束")
        try:
            _kill(pid)
        except OSError as exc:
            print(f"[WARN] 强杀 PID {pid} 失败：{exc}")

    time.sleep(0.5)
    still = [pid for pid in pids if _alive(pid)]
    storage.set_setting(SET_GO_PID, "")
    if still:
        print(f"[FAIL] 仍有进程未退出：{still}")
        return 1
    print("[OK] Go PXE 引擎已停止")
    return 0


def status() -> int:
    pids = _stored_pids() or _pids_by_binary()
    if not pids:
        print("Go PXE 引擎：未运行")
        return 1
    print(f"Go PXE 引擎：运行中 {pids}")
    print(f"  二进制  : {config.GO_PXE_BIN}")
    print(f"  管理端口: {config.GO_PXE_HOST}:{config.GO_PXE_PORT}")
    print(f"  HTTP Boot: {config.GO_PXE_HOST}:{config.GO_PXE_HTTP_PORT}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="停止 Go PXE 引擎（netboot）")
    parser.add_argument("--status", action="store_true", help="只查看运行状态")
    parser.add_argument("--wait", type=float, default=8.0, help="优雅停止等待秒数")
    args = parser.parse_args()
    return status() if args.status else stop(args.wait)


if __name__ == "__main__":
    raise SystemExit(main())
