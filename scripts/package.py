#!/usr/bin/env python3
"""x_ibmc 打包脚本：产出可拷贝到其他机器"一键安装即可运行"的分发包。

在**开发机**上执行（Windows / Linux 均可）：

    python scripts/package.py                 # 打成当前平台的分发包
    python scripts/package.py --build-web     # 先重新构建前端 SPA
    python scripts/package.py --build-go      # 先重新构建 Go PXE 引擎
    python scripts/package.py --with-tools    # 一并打包 tools_* 运维脚本
    python scripts/package.py --skip-zip      # 只生成目录，不压缩

产物（``dist-package/``）：::

    x_ibmc-5.7.0-win-amd64/
    ├── install.bat / install.sh     一键安装（建 venv + 装依赖 + 启动）
    ├── run.bat / run.sh / stop.*    启动 / 停止
    ├── xibmc/                       Python 包
    ├── web-xibmc/dist/              新版控制台 SPA 产物
    ├── _netboot_ref/bin/netboot*    Go PXE 引擎（可选）
    ├── tools_pxe/                   PXE 构建与诊断脚本
    ├── requirements*.txt            依赖清单
    └── README-部署.txt              使用说明

设计取舍：
- **不打成单文件 exe**。单文件 exe 每次启动要解包到临时目录、体积大、
  前端/Go 引擎换了要重新打包；目录分发包可以只换一个文件、也能直接
  ``pip install -e`` 调试。目标机只要有 Python 3.10+ 即可。
- 依赖用 ``pip install -r requirements.txt``，目标机需要能访问 PyPI
  （或配好国内源）。要完全离线可先 ``pip download`` 到 wheels/ 目录，
  安装脚本会自动优先使用（见 install.* 里的 OFFLINE 分支说明）。
"""

from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = Path(__file__).resolve().parent / "deploy"
OUT_DIR = ROOT / "dist-package"

# 必须随包分发的 Python 侧内容（目录名 → 是否需要存在）
PY_DIRS = ["xibmc"]
# tools_pxe 里的构建/获取脚本（build_netboot / fetch_netbootxyz）要随包分发
REQUIRED_TOOL_DIRS = ["tools_pxe"]
OPTIONAL_TOOL_DIRS = ["tools_remote", "tools_system"]
# 可选内容：存在才打进去
OPTIONAL_DIRS = [
    ("web-xibmc/dist", "新版控制台 SPA 产物"),
    ("_netboot_ref/bin", "Go PXE 引擎"),
]
FILES = ["requirements.txt", "requirements-optional.txt", ".env.example",
         "pytest.ini", "README.md"]
# 部署脚本：两类都要给，目标机器用对应那个
DEPLOY_FILES = ["install.bat", "install.sh", "run.bat", "run.sh",
                "stop.bat", "stop.sh", "run-hidden.vbs", "README-部署.txt"]

SKIP_DIR_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".git"}
SKIP_FILE_SUFFIX = {".pyc", ".pyo", ".log"}

# ---------------------------------------------------------------------------
# 部署脚本的编码 / 行尾规范（打包时强制转换，源模板一律用 UTF-8 书写）
#
# 为什么必须转，不能原样 copy：
# 1. .bat/.vbs -> cp936(GBK) + CRLF
#    cmd.exe 是按"当前代码页"逐字节解析批处理的，中文 Windows 代码页为 936。
#    UTF-8 的一个汉字占 3 字节，在 936 下会被按 2 字节一组错误切分，cmd 的行/块
#    偏移随之全部错位，于是后续每一行都被截断成碎片当成命令执行 —— 实测现象是
#    满屏 'al'、'thon'、'ISTER_SERVICE' 不是内部或外部命令（分别是 setlocal /
#    python / REGISTER_SERVICE 的残片），脚本根本走不到安装逻辑。
#    LF 行尾同样会破坏 cmd 的行定位，必须是 CRLF。
#    GBK 双字节的首字节 0x81-0xFE、次字节 0x40-0xFE，均不含 CR/LF 与引号括号，
#    因此即便目标机是英文 Windows（代码页 437）也只是中文显示为乱码，语法不坏。
# 2. .sh -> UTF-8 + LF
#    bash 遇到 CRLF 会把 \r 当成命令的一部分，报 '\r: command not found'，
#    且首行 shebang 失效导致无法 ./install.sh 直接执行。
# ---------------------------------------------------------------------------
DEPLOY_ENCODING = {".bat": "cp936", ".cmd": "cp936", ".vbs": "cp936"}
DEPLOY_NEWLINE = {".bat": "\r\n", ".cmd": "\r\n", ".vbs": "\r\n", ".sh": "\n"}


def write_deploy_script(src: Path, dst: Path) -> None:
    """按目标平台规范写出部署脚本：统一行尾 + 转换编码。

    源文件一律以 UTF-8 保存（便于版本管理与跨平台编辑）；读取时借助 Python
    通用换行把 CRLF/LF 归一为 \n，再按目标行尾写出。
    """
    text = src.read_text(encoding="utf-8")
    suffix = src.suffix.lower()
    newline = DEPLOY_NEWLINE.get(suffix)
    if newline is not None:
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", newline)

    encoding = DEPLOY_ENCODING.get(suffix, "utf-8")
    try:
        payload = text.encode(encoding)
    except UnicodeEncodeError as exc:
        # 不静默降级：编码不了的字符会让目标机脚本乱码或语法损坏
        raise SystemExit(
            f"[ERROR] {src.name} 含有 {encoding} 无法表示的字符（{exc}）；"
            f"请改用等价的中文字符，或把该提示改为英文"
        ) from exc

    # newline="" 禁止 Python 再次翻译换行，保证写出的就是我们要的字节
    with open(dst, "wb") as fh:
        fh.write(payload)


def version() -> str:
    """版本号：优先取前端 package.json，其次默认值。"""
    pkg = ROOT / "web-xibmc" / "package.json"
    if pkg.is_file():
        import json
        try:
            return str(json.loads(pkg.read_text(encoding="utf-8")).get("version") or "0.0.0")
        except (ValueError, OSError):
            pass
    return "0.0.0"


def platform_tag() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = {"amd64": "amd64", "x86_64": "amd64", "arm64": "arm64",
            "aarch64": "arm64", "i386": "x86", "i686": "x86"}.get(machine, machine)
    name = {"windows": "win", "linux": "linux", "darwin": "mac"}.get(system, system)
    return f"{name}-{arch}"


def run(cmd: list[str], cwd: Path = ROOT) -> None:
    print(f"[..] {' '.join(str(c) for c in cmd)}")
    result = subprocess.run(cmd, cwd=str(cwd))
    if result.returncode != 0:
        raise SystemExit(f"[ERROR] 命令失败（{result.returncode}）：{' '.join(map(str, cmd))}")


def build_frontend() -> None:
    dist = ROOT / "web-xibmc" / "dist"
    if dist.is_dir() and (dist / "index.html").is_file():
        print("[OK] 前端产物已存在，跳过构建（--build-web 可强制重建）")
        return
    npm = shutil.which("npm") or shutil.which("pnpm")
    if not npm:
        print("[WARN] 未找到 npm/pnpm，跳过前端构建（目标机将回退旧版界面）")
        return
    run([npm, "run", "build"], cwd=ROOT / "web-xibmc")


def build_go() -> None:
    go = shutil.which("go")
    script = ROOT / "tools_pxe" / "build_netboot.py"
    if not go or not script.is_file():
        print("[WARN] 未找到 Go 或构建脚本，跳过 Go 引擎构建")
        return
    run([sys.executable, str(script)])


def ignore(_dir: str, names: list[str]) -> set[str]:
    skipped = set(SKIP_DIR_NAMES)
    for name in names:
        if name in SKIP_DIR_NAMES or Path(name).suffix in SKIP_FILE_SUFFIX:
            skipped.add(name)
    return skipped


def copy_tree(src: Path, dst: Path) -> int:
    if not src.is_dir():
        return 0
    shutil.copytree(src, dst, ignore=ignore, dirs_exist_ok=True)
    return sum(1 for p in dst.rglob("*") if p.is_file())


def stage(target: Path, with_tools: bool) -> list[str]:
    """把运行所需内容铺进分发包目录，返回打包清单文本。"""
    manifest: list[str] = []

    for name in PY_DIRS + REQUIRED_TOOL_DIRS:
        count = copy_tree(ROOT / name, target / name)
        manifest.append(f"{name + '/':<24} {count} 个文件")

    tools = list(OPTIONAL_TOOL_DIRS) if with_tools else []
    for name in tools:
        count = copy_tree(ROOT / name, target / name)
        manifest.append(f"{name + '/':<24} {count} 个文件")

    for rel, note in OPTIONAL_DIRS:
        src = ROOT / rel
        if not src.is_dir():
            manifest.append(f"{rel + '/':<24} 缺失（{note}，目标机将回退）")
            continue
        count = copy_tree(src, target / rel)
        manifest.append(f"{rel + '/':<24} {count} 个文件（{note}）")

    for name in FILES:
        src = ROOT / name
        if src.is_file():
            shutil.copy2(src, target / name)
            manifest.append(f"{name:<24} {src.stat().st_size} 字节")

    for name in DEPLOY_FILES:
        src = DEPLOY / name
        if not src.is_file():
            raise SystemExit(f"[ERROR] 缺少部署模板：{src}")
        if name == "README-部署.txt":
            # 纯文本说明：用记事本/VSCode 打开，UTF-8 + BOM 最保险
            text = src.read_text(encoding="utf-8")
            (target / name).write_text(text, encoding="utf-8-sig", newline="\r\n")
        else:
            write_deploy_script(src, target / name)
    manifest.append(f"{'deploy scripts':<24} {len(DEPLOY_FILES)} 个（install/run/stop/README）")

    # Linux 脚本要可执行
    for name in ("install.sh", "run.sh", "stop.sh"):
        path = target / name
        if path.is_file():
            path.chmod(0o755)
    return manifest


def zip_dir(folder: Path) -> Path:
    """压缩成 zip（Windows 资源管理器 / Linux unzip 都能直接解开）。"""
    # 不能用 with_suffix：版本号里带点（5.7.0）会被当成后缀替换掉
    archive = folder.parent / f"{folder.name}.zip"
    if archive.exists():
        archive.unlink()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(folder.parent))
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description="x_ibmc 分发包打包")
    parser.add_argument("--build-web", action="store_true", help="先构建前端 SPA")
    parser.add_argument("--build-go", action="store_true", help="先构建 Go PXE 引擎")
    parser.add_argument("--with-tools", action="store_true",
                        help="一并打包 tools_* 运维脚本（默认只带 tools_pxe）")
    parser.add_argument("--skip-zip", action="store_true", help="只生成目录，不压缩")
    parser.add_argument("--output", default="", help="输出目录（默认 dist-package）")
    args = parser.parse_args()

    if sys.version_info < (3, 10):
        print("[ERROR] 打包脚本本身需要 Python 3.10+")
        return 1

    print("=" * 52)
    print("  x_ibmc 分发包打包")
    print("=" * 52)
    print(f"[OK] Python {platform.python_version()} @ {sys.platform}")

    if args.build_web:
        build_frontend()
    else:
        build_frontend()          # 产物不存在时会自动构建/提示
    if args.build_go:
        build_go()

    out_root = Path(args.output).resolve() if args.output else OUT_DIR
    out_root.mkdir(parents=True, exist_ok=True)
    name = f"x_ibmc-{version()}-{platform_tag()}"
    target = out_root / name
    if target.exists():
        shutil.rmtree(target)

    manifest = stage(target, args.with_tools)

    print()
    print("-" * 52)
    print(f"  分发包目录：{target}")
    for line in manifest:
        print(f"    {line}")
    print("-" * 52)

    if args.skip_zip:
        print(f"[OK] 完成（未压缩）：{target}")
        return 0

    archive = zip_dir(target)
    size_mb = archive.stat().st_size / 1024 / 1024
    print(f"[OK] 压缩包：{archive}（{size_mb:.1f} MB）")
    print()
    print("  传到目标机器后：")
    print("    Windows: 解压 → 双击 install.bat")
    print("    Linux  : tar xf 或 unzip → ./install.sh")
    print("  详见包内 README-部署.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
