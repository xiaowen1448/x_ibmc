"""轻量 env 文件加载：让打包版/计划任务也能吃到 xibmc.env 里的配置。

为什么需要它：
``config.py`` 的每一项配置都只从 ``os.environ`` 读取，本身**不解析任何 env 文件**。
在开发机上可以靠外层脚本 ``set -a; . ./xibmc.env`` 注入，但 Windows 端历史上只在
run.bat 里抠出了 ``XIBMC_PORT`` 一个变量，``XIBMC_HOST``、``XIBMC_WEB_DIST`` 等
全都没进环境 —— 表现为配置写了却不生效（例如服务只绑 127.0.0.1、界面指向了别的产物目录）。
经由计划任务/开机自启直接拉起进程时更是完全绕过 run 脚本。

因此把加载动作放进程序自身：无论从 bat / sh / systemd / 计划任务 / 裸命令行启动，
配置都能生效，且只有一个真实来源。

约定：
- 查找顺序 ``xibmc.env`` → ``.env``，都存在则先者生效（后者仅补前者缺的键）；
- **真实环境变量优先**，env 文件只填补缺省值（与 python-dotenv 默认行为一致），
  这样 CI / 容器 / 手工 ``set X=...`` 仍能覆盖；
- 不依赖第三方库，避免给 requirements 增加新依赖。
"""

from __future__ import annotations

import os
from pathlib import Path

# 与 config.BASE_DIR 同源：本文件在 xibmc/ 下，上一级即项目根
BASE_DIR = Path(__file__).resolve().parent.parent

# 候选文件名，按优先级排列
ENV_FILE_NAMES = ("xibmc.env", ".env")


def find_env_files(base: Path | None = None) -> list[Path]:
    """返回实际存在的 env 文件路径（按优先级顺序）。"""
    root = base or BASE_DIR
    return [root / name for name in ENV_FILE_NAMES if (root / name).is_file()]


def _strip_value(raw: str) -> str:
    """去掉行尾 CR/LF 与首尾空白，并按需剥掉成对引号。

    CRLF 文件用记事本编辑后极易带上 \\r，直接 set 进环境会让
    ``--port 8787\\r`` 这类参数解析失败，故必须显式剥离。
    """
    value = raw.replace("\r", "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def parse_env_text(text: str) -> dict[str, str]:
    """解析 env 文件内容，返回键值字典。

    支持 ``#`` 注释行、空行、``export KEY=VALUE`` 前缀、引号包裹的值。
    不解析行内注释（``KEY=v # c`` 会把 ``# c`` 当作值的一部分），
    这是与多数 dotenv 实现一致的保守行为，避免密码里含 ``#`` 被截断。
    """
    result: dict[str, str] = {}
    for line in text.replace("\ufeff", "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            stripped = stripped[len("export "):].lstrip()
        if "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        key = key.strip()
        if not key:
            continue
        result[key] = _strip_value(value)
    return result


def load_env(base: Path | None = None, override: bool = False) -> list[str]:
    """把 env 文件里的键值注入 ``os.environ``，返回实际写入的键名列表。

    :param base: 查找目录，默认项目根
    :param override: True 时覆盖已存在的环境变量（默认 False，环境变量优先）
    """
    applied: list[str] = []
    for path in find_env_files(base):
        try:
            data = parse_env_text(path.read_text(encoding="utf-8-sig"))
        except OSError:
            continue
        for key, value in data.items():
            if key in os.environ and not override:
                continue
            os.environ[key] = value
            applied.append(key)
    return applied


if __name__ == "__main__":  # pragma: no cover - 便于排查：python -m xibmc.envfile
    for _name in ENV_FILE_NAMES:
        _path = BASE_DIR / _name
        print(f"{'[存在]' if _path.is_file() else '[缺失]'} {_path}")
    _applied = load_env()
    print(f"已注入 {len(_applied)} 个变量: {', '.join(_applied) or '(无)'}")
