"""测试共用的微型 ISO 构造器（pycdlib 真实生成，不是打桩）。

为什么需要真实 ISO：eiso 的核心承诺是"按字节区间直读 ISO 内部文件"，
桩对象回答不了"读出来的字节和 pycdlib 抽出来的是否一致"。这里用 pycdlib
现造几百字节的 ISO，三种命名空间都能生成：

* ``joliet=True``  → Joliet（Linux 介质常见，保留真实大小写）；
* ``udf="2.60"``   → UDF（Windows 安装介质是纯 UDF）；
* 都不开           → 纯 ISO9660（名字全大写 + ``;1`` 版本号，兜底路径）。

pycdlib 的坑（踩过才知道）：``iso_path`` 必须写成 ISO9660 规范形态
（大写 + ``;1`` 版本号），``joliet_path`` 才保留真实大小写；只给
``joliet_path`` 不给 ``iso_path``，解析父目录时会报 "Could not find path"。

用法::

    make_iso(tmp_path / "u.iso", {"/casper/vmlinuz": b"MZ..."}, joliet=True)
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Mapping, Optional


def _iso9660_path(path: str, is_dir: bool = False) -> str:
    """ISO9660 规范形态：大写 + 文件末段带 ``;1`` 版本号。

    目录**不带** ``;1``——ISO9660 的版本号只用于文件记录，
    给目录加上反而让 pycdlib 找不到父目录。
    """
    parts = [p for p in path.strip("/").split("/") if p]
    if not parts:
        return "/"
    head = "/" + "/".join(p.upper() for p in parts[:-1]) if len(parts) > 1 else ""
    last = parts[-1].upper()
    return f"{head}/{last};1" if not is_dir else f"{head}/{last}"


def _path_kwargs(path: str, *, joliet: bool, rock_ridge: bool,
                 udf: Optional[str], is_dir: bool) -> dict:
    """同一路径按已启用的命名空间各报一份。"""
    if udf:
        return {"udf_path": path}
    kw: dict[str, str] = {"iso_path": _iso9660_path(path, is_dir=is_dir)}
    if joliet:
        kw["joliet_path"] = path
    if rock_ridge:
        # rr_name 只收 basename，不是路径
        kw["rr_name"] = path.rstrip("/").rsplit("/", 1)[-1]
    return kw


def make_iso(path: Path, files: Mapping[str, bytes], *,
             joliet: bool = False, rock_ridge: bool = False,
             udf: Optional[str] = None,
             interchange_level: int = 3) -> Path:
    """造一个包含 ``files``（ISO 内绝对路径 → 内容）的微型 ISO。"""
    import pycdlib

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    iso = pycdlib.PyCdlib()
    # joliet/rock_ridge 的"关"写法：level 传 1 / 空串
    iso.new(interchange_level=interchange_level,
            joliet=3 if joliet else 1,
            rock_ridge="1.09" if rock_ridge else "",
            udf=udf)
    # pycdlib 的 add_fp 只记下 fp 与长度，真正读数据发生在 write() 时刻，
    # 因此这些 BytesIO 必须活到 write 之后才能关
    open_fps: list[io.BytesIO] = []
    try:
        for inner, blob in files.items():
            parts = [p for p in inner.strip("/").split("/") if p]
            if not parts:
                continue
            # 逐级建目录：pycdlib 不会自动创建中间层
            walked = ""
            for seg in parts[:-1]:
                walked = f"{walked}/{seg}"
                try:
                    iso.add_directory(**_path_kwargs(
                        walked, joliet=joliet, rock_ridge=rock_ridge,
                        udf=udf, is_dir=True))
                except Exception:  # noqa: BLE001 - 已存在或该命名空间免建
                    pass
            fp = io.BytesIO(blob)
            open_fps.append(fp)
            iso.add_fp(fp, len(blob), **_path_kwargs(
                inner, joliet=joliet, rock_ridge=rock_ridge, udf=udf,
                is_dir=False))
        iso.write(str(path))
    finally:
        for fp in open_fps:
            fp.close()
        iso.close()
    return path
