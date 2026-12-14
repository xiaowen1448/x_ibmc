"""eiso：ISO 内部文件的按需读取——替代整盘解包。

背景（对应"抛弃解包、按需直读 ISO 内部文件"的重构）：

老链路把每个 ISO 整盘解到 ``data/pxe/trees``（现场 8 个镜像占了 30GB），
再把 vmlinuz/initrd 抽到 ``data/pxe/images``，anaconda/casper 靠
``inst.repo=<目录树>`` / ``netboot=nfs:<目录树>`` 读安装源。磁盘与
一次性提取时间都是 ISO 大小的量级。

思路与 netboot.xyz 一致：**ISO 保持原样，服务端按需读出内部文件**。
pycdlib 的 ``get_file_byte_extents()`` 能给出文件在 ISO 里的连续字节区间，
于是读 ``<ISO>/casper/vmlinuz`` 就是一次 ``seek+read``——不解压、不占盘、
Range 请求天然支持（iPXE 的 httpblock 按 512 字节块随机读，正好命中）。

对外寻址用虚拟路径（``/eiso/id/<n>``、``/eiso/pmd5/<md5>``），
应答文件里也能直接写 ``$$VT_IMG_ID_HTTP_URL$$`` 当安装源。

命名空间按 Joliet → Rock Ridge → UDF → ISO9660 顺序挑第一种能遍历的：
前三种保留真实大小写（``.treeinfo`` / ``Packages`` 这些名字安装器是大小写
敏感地请求的）；Windows 安装介质是纯 UDF（无 Joliet/Rock Ridge），
漏掉 UDF 就会把 Windows 全线挡死；ISO9660 只能是兜底，名字全大写且带
``;1`` 版本号，客户端请求 ``.treeinfo`` 会 404。
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

log = logging.getLogger("xibmc.imaging.eiso")

# pycdlib 的寻址关键字 → walk 时是否要剥掉 ";1" 版本号。
# 顺序即优先级：保留大小写的命名空间优先，ISO9660 兜底。
_NAMESPACES: tuple[tuple[str, bool], ...] = (
    ("joliet_path", False),
    ("rr_path", False),
    ("udf_path", False),
    ("iso_path", True),
)

# 单个 ISO 句柄池上限：pycdlib open 要解析整张 ISO 的目录结构，
# 大 ISO（Windows 6.6GB）实测 0.1~0.3s，池太小会让每次请求都重新打开。
_MAX_OPEN_HANDLES = 6
# 句柄空闲多久后关闭（秒）：PXE 装机是突发流量，保持几分钟足够覆盖
# 一台机器的整个安装过程（内核→initrd→squashfs→repodata）。
_HANDLE_IDLE_TTL = 300

_UNSAFE = re.compile(r"[^0-9A-Za-z._-]+")


# ------------------------- 数据结构 -------------------------

@dataclass(frozen=True)
class EisoEntry:
    """ISO 内部的一项（文件或目录）。"""

    name: str
    is_dir: bool
    size: int = 0
    #: ISO 里的原始名（ISO9660 兜底命名空间带 ``;1`` 版本号）。
    #: 列目录给客户端看的用 ``name``，取字节区间必须用 ``real``。
    real: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "dir": self.is_dir, "size": self.size}


class EisoFile:
    """ISO 内部某个文件的只读视图（按字节区间直读，不落盘）。"""

    __slots__ = ("_fh", "_extents", "_size", "_pos")

    def __init__(self, fh, extents: list[tuple[int, int]], size: int):
        self._fh = fh
        self._extents = extents          # [(绝对偏移, 长度), ...] 已按偏移升序
        self._size = size
        self._pos = 0

    @property
    def size(self) -> int:
        return self._size

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence == os.SEEK_SET:
            self._pos = max(0, offset)
        elif whence == os.SEEK_CUR:
            self._pos = max(0, self._pos + offset)
        else:  # os.SEEK_END
            self._pos = max(0, self._size + offset)
        return self._pos

    def tell(self) -> int:
        return self._pos

    def read(self, size: int = -1) -> bytes:
        if self._pos >= self._size:
            return b""
        if size is None or size < 0:
            end = self._size
        else:
            end = min(self._size, self._pos + size)
        data = self.read_range(self._pos, end - self._pos)
        self._pos = end
        return data

    def read_range(self, start: int, length: int) -> bytes:
        """读 ``[start, start+length)`` 区间，跨区间自动拼接。

        iPXE 的 httpblock 用 512 字节块随机读，Range 请求可能落在任意
        区间边界上，所以这里不能假设"一次 read 覆盖一个区间"。
        """
        if start < 0 or length <= 0 or start >= self._size:
            return b""
        end = min(self._size, start + length)
        out = bytearray()
        # extents 里是**绝对文件偏移**，而 start/end 是文件内相对偏移，
        # 两者不能直接比——先算出每个区间覆盖的相对区间再换算。
        rel = 0
        for offset, seg_len in self._extents:
            seg_rel_end = rel + seg_len
            if seg_rel_end <= start:
                rel = seg_rel_end
                continue
            if rel >= end:
                break
            lo = offset + (start - rel if start > rel else 0)
            hi = offset + min(seg_len, end - rel)
            self._fh.seek(lo)
            chunk = self._fh.read(hi - lo)
            if not chunk:
                break
            out += chunk
            rel = seg_rel_end
            if len(out) >= end - start:
                break
        return bytes(out)

    def close(self) -> None:  # noqa: D102 - 句柄由 IsoHandle 统一管理
        return


# ------------------------- ISO 句柄 -------------------------

def normalize_inner(path: str) -> str:
    """把请求里的 ISO 内部路径归一成 ``/a/b`` 形式；越界返回空串。"""
    raw = (path or "").strip().replace("\\", "/")
    if not raw:
        return "/"
    parts: list[str] = []
    for seg in raw.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            return ""                      # 拒绝上跳
        parts.append(seg)
    return "/" + "/".join(parts)


class IsoHandle:
    """一个已打开的 ISO：命名空间探测 + 目录缓存 + 文件读取。"""

    def __init__(self, path: Path):
        self.path = path
        self._iso = None
        self._fh = None
        self._kind = ""
        self._dirs: dict[str, tuple[EisoEntry, ...]] = {}
        self._lock = threading.Lock()
        self.last_used = time.monotonic()
        self._open()

    # ---------- 打开 ----------

    def _open(self) -> None:
        import pycdlib

        self._iso = pycdlib.PyCdlib()
        self._iso.open(str(self.path))
        self._fh = open(self.path, "rb")
        self._kind = self._detect_namespace()

    def _detect_namespace(self) -> str:
        """挑第一种**根目录真有内容**的命名空间关键字。

        不能只看"walk 不报错"：pycdlib 造出来的 ISO 常常带一个空的 Joliet
        卷描述符（``has_joliet()`` 为真但一条记录都没有），按"不报错"挑就会
        选中它，随后所有路径都列不出来——现场表现是菜单里每条都缺引导文件。
        UDF-only 的 Windows 介质同理（Joliet VD 在、记录不在）。
        """
        fallback = ""
        for kw, _strip in _NAMESPACES:
            try:
                for _dp, dirs, files in self._iso.walk(**{kw: "/"}):
                    if dirs or files:
                        return kw
                    break
            except Exception:  # noqa: BLE001 - 这种命名空间不可用，试下一种
                continue
            if not fallback:
                fallback = kw
        # 全都空的 ISO（或空白介质）：留一个可用值，让 stat 报"打不开"
        # 而不是在这里崩掉
        return fallback or "joliet_path"

    @property
    def kind(self) -> str:
        return self._kind

    # ---------- 目录 ----------

    def listdir(self, inner: str) -> Optional[list[EisoEntry]]:
        """列目录；路径不存在或不是目录时返回 None。"""
        path = normalize_inner(inner)
        if not path:
            return None
        with self._lock:
            cached = self._dirs.get(path)
            if cached is not None:
                self.last_used = time.monotonic()
                return list(cached)
        entries = self._walk_dir(path)
        if entries is None:
            return None
        with self._lock:
            self._dirs[path] = tuple(entries)
            self.last_used = time.monotonic()
        return list(entries)

    def _walk_dir(self, path: str) -> Optional[list[EisoEntry]]:
        kw = self._kind
        # ISO9660 兜底命名空间的 walk 对大小写敏感：客户端请求
        # ``/images/pxeboot`` 时必须翻成 ``/IMAGES/PXEBOOT`` 才找得到
        walk_path = self._canonical_dir(path) if kw == "iso_path" else path
        try:
            found = False
            out: list[EisoEntry] = []
            for dp, dirs, files in self._iso.walk(**{kw: walk_path}):
                found = True
                if dp.rstrip("/") != walk_path.rstrip("/"):
                    # walk 是递归的；只要目标那一层的直接子项
                    continue
                for name in dirs:
                    out.append(EisoEntry(name=self._clean(name), is_dir=True,
                                         real=name))
                for name in files:
                    out.append(EisoEntry(name=self._clean(name), is_dir=False,
                                         size=self._file_size(path, name),
                                         real=name))
                break
            if not found:
                return None
            return sorted(out, key=lambda e: (not e.is_dir, e.name.lower()))
        except Exception as exc:  # noqa: BLE001 - 路径不存在/不可读统一按 None
            log.debug("eiso 列目录失败 %s:%s: %s", self.path.name, path, exc)
            return None

    def _canonical_dir(self, path: str) -> str:
        """把规范目录路径翻成 ISO9660 命名空间里的真实写法。

        pycdlib 的 ``walk(iso_path=...)`` 大小写敏感且目录名不带 ``;1``，
        而客户端按 ``/images/pxeboot`` 这类真实名字请求。这里逐段向父目录
        清单反查真实名，查不到就大写兜底。

        递归深度 = 路径段数，且每一级都查更短的前缀，必然终止。
        """
        segments = [s for s in (path or "").split("/") if s]
        canonical = ""
        for seg in segments:
            entries = self.listdir(canonical or "/") or []
            hit = next((e for e in entries if e.name.lower() == seg.lower()),
                       None)
            real = (hit.real if hit and hit.real else seg.upper())
            if real.upper().endswith(";1"):
                real = real[:-2]
            canonical = f"{canonical}/{real}"
        return canonical or "/"

    def _clean(self, name: str) -> str:
        """ISO9660 兜底命名空间的名字形如 ``BOOT.CFG;1`` / ``VMLINUZ;1``。

        版本号是 ISO9660 的规范要求，客户端按 ``.treeinfo`` 这类真实名字
        请求时对不上，所以列目录时就剥掉；``;1`` 本身不是路径分隔符，
        直接切分不会误伤带分号的文件名。
        """
        if self._kind == "iso_path" and name.endswith(";1"):
            return name[:-2]
        return name
    def _file_size(self, dir_path: str, name: str) -> int:
        inner = f"{dir_path.rstrip('/')}/{name}"
        try:
            return sum(length for _off, length in
                       self._iso.get_file_byte_extents(**{self._kind: inner}))
        except Exception:  # noqa: BLE001 - 尺寸拿不到不影响列出文件名
            return 0

    # ---------- 文件 ----------

    def stat(self, inner: str) -> Optional[EisoEntry]:
        """查 ISO 内部路径；不存在返回 None。"""
        path = normalize_inner(inner)
        if not path:
            return None
        parent, _, name = path.rpartition("/")
        if not name:
            return EisoEntry(name="", is_dir=True)
        entries = self.listdir(parent or "/")
        if entries is None:
            return None
        for entry in entries:
            if entry.name == name:
                return entry
        # ISO9660 兜底命名空间的请求名大小写可能不一致（客户端要 .treeinfo，
        # ISO 里是 .TREEINFO;1）；目录清单已剥过版本号，这里再比一次大写
        for entry in entries:
            if entry.name.upper() == name.upper():
                return entry
        return None

    def open_file(self, inner: str) -> Optional[EisoFile]:
        path = normalize_inner(inner)
        if not path or path == "/":
            return None
        try:
            extents = [(int(off), int(length)) for off, length in
                       self._iso.get_file_byte_extents(**{self._kind: self._real_path(path)})]
        except Exception as exc:  # noqa: BLE001
            log.debug("eiso 取字节区间失败 %s:%s: %s", self.path.name, path, exc)
            return None
        if not extents:
            return None
        extents.sort(key=lambda e: e[0])
        size = sum(length for _off, length in extents)
        return EisoFile(self._fh, extents, size)

    def _real_path(self, path: str) -> str:
        """把规范路径翻译成 ISO 里的真实路径。

        Joliet/RR/UDF 三种命名空间原名即规范名，直接返回；ISO9660 兜底
        命名空间的名字带 ``;1`` 且全大写，客户端请求 ``/boot.cfg`` 时必须
        翻译成 ``/BOOT.CFG;1`` 才取得到字节区间。
        """
        if self._kind != "iso_path":
            return path
        segments = [s for s in path.split("/") if s]
        real_segments: list[str] = []
        parent = ""
        for seg in segments:
            entries = self.listdir(parent or "/")
            hit = next((e for e in (entries or [])
                        if e.name.lower() == seg.lower()), None)
            if hit is not None and hit.real:
                real_segments.append(hit.real)
            elif seg.upper().endswith(";1"):
                real_segments.append(seg.upper())
            else:
                real_segments.append(seg.upper() + ";1")
            parent = f"{parent}/{seg}"
        return "/" + "/".join(real_segments)

    def read_all(self, inner: str) -> Optional[bytes]:
        handle = self.open_file(inner)
        if handle is None:
            return None
        return handle.read()

    def close(self) -> None:
        for closer in (self._fh, self._iso):
            try:
                if closer is not None:
                    closer.close()
            except Exception:  # noqa: BLE001 - 关闭失败不影响后续重新打开
                pass
        self._fh = None
        self._iso = None
        self._dirs.clear()


# ------------------------- 句柄池 -------------------------

class _HandlePool:
    """按 ISO 路径缓存打开的句柄（LRU + 空闲 TTL）。"""

    def __init__(self, capacity: int = _MAX_OPEN_HANDLES,
                 ttl: float = _HANDLE_IDLE_TTL):
        self._items: "OrderedDict[str, IsoHandle]" = OrderedDict()
        self._lock = threading.Lock()
        self._capacity = max(1, capacity)
        self._ttl = ttl

    def get(self, path: Path) -> IsoHandle:
        key = str(path)
        with self._lock:
            handle = self._items.get(key)
            if handle is not None:
                handle.last_used = time.monotonic()
                self._items.move_to_end(key)
                return handle
        handle = IsoHandle(path)
        with self._lock:
            old = self._items.pop(key, None)
            if old is not None:
                old.close()
            self._items[key] = handle
            self._evict_locked()
        return handle

    def _evict_locked(self) -> None:
        while len(self._items) > self._capacity:
            _key, victim = self._items.popitem(last=False)
            victim.close()

    def close_idle(self) -> int:
        now = time.monotonic()
        closed = 0
        with self._lock:
            for key, handle in list(self._items.items()):
                if now - handle.last_used > self._ttl:
                    self._items.pop(key, None)
                    handle.close()
                    closed += 1
        return closed

    def close_all(self) -> None:
        with self._lock:
            for handle in self._items.values():
                handle.close()
            self._items.clear()


_POOL = _HandlePool()


# ------------------------- 虚拟寻址索引 -------------------------

def pmd5_of(rel_path: str) -> str:
    """PMD5：ISO 相对 ISO 目录的路径（正斜杠）的 MD5。

    与历史 iVentoy 实现一致（``echo -n Linux/CentOS-7.iso | md5sum``），
    这样同一套 ``/eiso/pmd5/<值>`` 地址在两边语义相同，应答文件可以直接
    照抄 iVentoy 文档里的例子。
    """
    return hashlib.md5(rel_path.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EisoRef:
    """一个 ISO 的虚拟寻址信息。"""

    iso_id: int
    pmd5: str
    rel_path: str          # 相对 ISO 目录（正斜杠）
    filename: str
    size: int
    mtime: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.iso_id,
            "pmd5": self.pmd5,
            "path": self.rel_path,
            "filename": self.filename,
            "size": self.size,
            "url": f"/api/image-lib/eiso/id/{self.iso_id}",
            "pmd5_url": f"/api/image-lib/eiso/pmd5/{self.pmd5}",
        }


class EisoIndex:
    """ISO 目录的虚拟寻址表：``id`` 与 ``pmd5`` 两种键都能定位到文件。

    ID 按文件名字典序分配，同一次扫描内稳定；重新扫描（新增/删除 ISO）
    后会变，因此**应答文件里不要烤死数字 ID**，用 ``pmd5`` 或让菜单渲染时
    实时取（``$$VT_IMG_ID_HTTP_URL`` 就是渲染期展开的）。
    """

    def __init__(self, iso_dir: Path):
        self._iso_dir = Path(iso_dir)
        self._by_id: dict[int, EisoRef] = {}
        self._by_pmd5: dict[str, EisoRef] = {}
        self._by_rel: dict[str, EisoRef] = {}
        self._lock = threading.Lock()
        self._scanned_at = 0.0
        self._rescan_if_stale()

    # ---------- 扫描 ----------

    def _rescan_if_stale(self, force: bool = False, max_age: float = 2.0) -> None:
        now = time.monotonic()
        if not force and now - self._scanned_at < max_age:
            return
        with self._lock:
            self._scan_locked()
            self._scanned_at = now

    def _scan_locked(self) -> None:
        by_id: dict[int, EisoRef] = {}
        by_pmd5: dict[str, EisoRef] = {}
        by_rel: dict[str, EisoRef] = {}
        if self._iso_dir.is_dir():
            files = sorted(
                (p for p in self._iso_dir.rglob("*")
                 if p.is_file() and p.suffix.lower() in (".iso", ".img")),
                key=lambda p: str(p).lower())
            index = 0
            for path in files:
                try:
                    rel = path.relative_to(self._iso_dir).as_posix()
                    st = path.stat()
                except (OSError, ValueError):
                    continue
                if st.st_size <= 0:
                    # 0 字节占位文件（下载中断的残留）不该占一个虚拟 ID，
                    # 否则菜单里会出现一条必然失败的条目
                    continue
                index += 1
                ref = EisoRef(iso_id=index, pmd5=pmd5_of(rel), rel_path=rel,
                              filename=path.name, size=st.st_size,
                              mtime=st.st_mtime)
                by_id[index] = ref
                by_pmd5[ref.pmd5] = ref
                by_rel[rel] = ref
        self._by_id, self._by_pmd5, self._by_rel = by_id, by_pmd5, by_rel

    def refresh(self) -> None:
        self._rescan_if_stale(force=True)

    # ---------- 查询 ----------

    def entries(self) -> list[EisoRef]:
        self._rescan_if_stale()
        with self._lock:
            return list(self._by_id.values())

    def resolve(self, key: str) -> Optional[EisoRef]:
        """按数字 ID、PMD5 或 ISO 文件名/相对路径找 ISO；找不到返回 None。"""
        self._rescan_if_stale()
        text = (key or "").strip().lower()
        if not text:
            return None
        with self._lock:
            if text.isdigit():
                found = self._by_id.get(int(text))
                if found is not None:
                    return found
            found = self._by_pmd5.get(text)
            if found is not None:
                return found
            # 文件名/相对路径也认：调用方手里常常只有文件名
            # （ISO 目录记录、菜单条目），让它先去撞一次比每个调用点都写
            # ``by_rel(...).iso_id`` 省事
            return self._by_rel.get(text) or self._by_rel.get(
                (key or "").replace("\\", "/"))

    def by_rel(self, rel_path: str) -> Optional[EisoRef]:
        self._rescan_if_stale()
        with self._lock:
            return self._by_rel.get((rel_path or "").replace("\\", "/"))

    def path_of(self, key: str) -> Optional[Path]:
        ref = self.resolve(key)
        if ref is None:
            return None
        path = self._iso_dir / ref.rel_path
        return path if path.is_file() else None

    # ---------- 打开 ----------

    def open(self, key: str) -> Optional[IsoHandle]:
        path = self.path_of(key)
        if path is None:
            return None
        try:
            return _POOL.get(path)
        except Exception as exc:  # noqa: BLE001 - 坏 ISO 不能把菜单/HTTP 带崩
            log.warning("打开 ISO 失败 %s: %s", path.name, exc)
            return None


_INDEX: Optional[EisoIndex] = None
_INDEX_LOCK = threading.Lock()


def iso_dir() -> Path:
    """ISO 服务目录（原版 ISO 的存放处，``data/images``）。

    走 ``xibmc.pxe.iso_dir()`` 而不是自己拼 ``config.DATA_DIR``：那是
    全项目唯一的 ISO 目录访问点（尊重 settings 里的自定义目录），
    两处各算一份必然漂移。
    """
    from .. import media as media_svc
    return Path(media_svc.iso_dir())


def index() -> EisoIndex:
    """进程级索引单例。"""
    global _INDEX
    with _INDEX_LOCK:
        if _INDEX is None:
            _INDEX = EisoIndex(iso_dir())
        return _INDEX


def reset_index() -> None:
    """丢弃索引与句柄池（ISO 目录变更后由调用方触发）。"""
    global _INDEX
    with _INDEX_LOCK:
        _POOL.close_all()
        _INDEX = None


def open_iso(key: str) -> Optional[IsoHandle]:
    return index().open(key)


def housekeep() -> int:
    """关闭空闲句柄；由服务后台任务周期性调用。"""
    return _POOL.close_idle()


def housekeep_all() -> int:
    """强制关闭全部句柄（PXE 服务停止时调用，避免占着 ISO 文件句柄）。"""
    _POOL.close_all()
    return 0
