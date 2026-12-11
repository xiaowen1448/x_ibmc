"""归档（zip / tar.gz）的只读辅助。

推送上来的包不解压：直接按条目名读，省一次磁盘拷贝，
也避免把几百 MB 日志在平台上摊开两份。
"""

from __future__ import annotations

import tarfile
import zipfile
from pathlib import Path
from typing import Any, Optional


def _normalize(name: str) -> str:
    return str(name or "").replace("\\", "/").lstrip("./")


def is_archive(path: Path) -> bool:
    if not path.is_file():
        return False
    return zipfile.is_zipfile(path) or tarfile.is_tarfile(path)


def entries(path: Path) -> list[dict[str, Any]]:
    """列出包内条目；认不出的格式按单文件处理。"""
    out: list[dict[str, Any]] = []
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    out.append({"path": _normalize(info.filename),
                                "size": int(info.file_size), "source": "push",
                                "remote": "", "mtime": 0.0})
            return out
        if tarfile.is_tarfile(path):
            with tarfile.open(path) as tf:
                for member in tf.getmembers():
                    if not member.isfile():
                        continue
                    out.append({"path": _normalize(member.name),
                                "size": int(member.size), "source": "push",
                                "remote": "", "mtime": 0.0})
    except Exception:  # noqa: BLE001 - 损坏的包按单文件兜底
        pass
    if not out and path.is_file():
        out.append({"path": path.name, "size": path.stat().st_size,
                    "source": "push", "remote": "", "mtime": 0.0})
    return out


def read_entry(path: Path, rel: str, max_bytes: int = 0) -> Optional[bytes]:
    """按条目名读取内容；不存在返回 None。``max_bytes`` 为 0 表示不截断。"""
    target = _normalize(rel)
    if not path.is_file():
        return None
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                for name in zf.namelist():
                    if _normalize(name) == target:
                        with zf.open(name) as fh:
                            return fh.read(max_bytes) if max_bytes else fh.read()
            return None
        if tarfile.is_tarfile(path):
            with tarfile.open(path) as tf:
                for member in tf.getmembers():
                    if member.isfile() and _normalize(member.name) == target:
                        fh = tf.extractfile(member)
                        if fh is None:
                            return None
                        return fh.read(max_bytes) if max_bytes else fh.read()
            return None
    except Exception:  # noqa: BLE001
        return None
    return None


def entry_size(path: Path, rel: str) -> Optional[int]:
    """条目体积；不存在返回 None。"""
    target = _normalize(rel)
    if not path.is_file():
        return None
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                for info in zf.infolist():
                    if not info.is_dir() and _normalize(info.filename) == target:
                        return int(info.file_size)
            return None
        if tarfile.is_tarfile(path):
            with tarfile.open(path) as tf:
                for member in tf.getmembers():
                    if member.isfile() and _normalize(member.name) == target:
                        return int(member.size)
    except Exception:  # noqa: BLE001
        return None
    return None
