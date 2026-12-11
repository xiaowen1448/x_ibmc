"""IPMI 兜底适配器（老固件 / 不支持 Redfish 的机型，主要覆盖电源）。

优先使用 pyghmi；未安装时优雅降级并给出安装提示。
"""

from __future__ import annotations

import asyncio
from typing import Any

from .base import BmcAdapter, C_INFO, C_POWER, NotSupported

try:
    from pyghmi.ipmi import command as _ipmi_command  # type: ignore
    _HAS_PYGHMI = True
except Exception:  # pragma: no cover - 依赖缺失时降级
    _HAS_PYGHMI = False

# 统一动作 → IPMI 语义（on/off/cycle/reset 由 pyghmi 直接支持）
_VALID = {"on", "off", "reset", "cycle", "nmi"}


class IpmiAdapter(BmcAdapter):
    vendor = "ipmi"
    capabilities = (C_INFO, C_POWER)

    def _require(self) -> None:
        if not _HAS_PYGHMI:
            raise NotSupported(C_POWER, "需要安装 pyghmi：pip install pyghmi")

    def _command(self) -> Any:
        self._require()
        return _ipmi_command.Command(
            bmc=self.host,
            userid=self.username,
            password=self.password,
        )

    async def set_power(self, action: str) -> None:
        if action not in _VALID:
            raise NotSupported(C_POWER, f"IPMI 不支持动作 {action}")

        def _run() -> None:
            cmd = self._command()
            cmd.set_power(action, wait=True)

        await asyncio.get_running_loop().run_in_executor(None, _run)

    async def get_info(self) -> dict[str, Any]:
        def _run() -> dict[str, Any]:
            cmd = self._command()
            return cmd.get_power()

        data = await asyncio.get_running_loop().run_in_executor(None, _run)
        return {
            "power_state": str(data.get("powerstate", "unknown")),
            "model": None,
            "serial": None,
            "bios_version": None,
            "bmc_version": None,
            "raw": {"ipmi": True},
        }
