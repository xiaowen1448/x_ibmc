"""eiso / riso：ISO 内部文件与整块 ISO 的按需 HTTP 分发。

对应"抛弃整盘解包"重构的对外接口，寻址方式：

    /pxe/eiso/id/<n>                      ISO 根目录索引
    /pxe/eiso/id/<n>/casper/vmlinuz       ISO 内部文件（按需读，不解包）
    /pxe/eiso/pmd5/<md5>/Packages/x.rpm   同上，按路径 MD5 寻址
    /pxe/riso/id/<n>.iso                  整块 ISO（Range 支持）
    /pxe/riso/pmd5/<md5>.iso              同上

客户端拿它当安装源：RHEL 系 ``inst.repo=http://<控制台>/pxe/eiso/id/1/``；
iPXE 的 ``kernel`` / ``initrd`` 直接指到 ``/pxe/eiso/id/1/images/pxeboot/vmlinuz``。
iPXE 的 httpblock（``sanboot http://…``）按 512 字节块随机读，因此这里必须
正确处理 Range——``eiso.IsoHandle.read_range`` 已按字节区间直读 ISO，
本模块只负责把 HTTP Range 语义翻译过去。
"""

from __future__ import annotations

import logging
import os
import time
from email.utils import formatdate
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from starlette.background import BackgroundTask
from starlette.responses import Response, StreamingResponse

from ...pxe_local import eiso, transfer_monitor

log = logging.getLogger("xibmc.api.routes.eiso")

serve_router = APIRouter()

# 单次读块：1MiB。太小则 HTTP 往返过多，太大则 Range 请求的内存峰值升高
# （iPXE 只读 512 字节块，块大小主要影响顺序读时的吞吐）。
_CHUNK = 1 << 20
# 浏览器直接打开目录索引时的标题
_INDEX_TITLE = "x_ibmc eiso index"


def _client_ip(request: Request) -> str:
    """取客户端真实 IP（与 local_pxe 同一套：先 X-Forwarded-For，再 peer）。"""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""


def _parse_range(header: str, size: int) -> Optional[tuple[int, int]]:
    """解析单段 ``Range: bytes=start-end``；多段/非法返回 None（= 整段发）。"""
    raw = (header or "").strip()
    if not raw.startswith("bytes="):
        return None
    spec = raw[len("bytes="):].split(",")[0].strip()
    if "-" not in spec:
        return None
    start_text, _, end_text = spec.partition("-")
    try:
        if not start_text:
            # 后缀区间：bytes=-500 取最后 500 字节
            if not end_text:
                return None
            length = int(end_text)
            if length <= 0:
                return None
            start = max(0, size - length)
            return start, size - 1
        start = int(start_text)
        end = int(end_text) if end_text else size - 1
    except ValueError:
        return None
    if start < 0 or start >= size:
        return None
    return start, min(end, size - 1)


def _etag_of(handle: eiso.IsoHandle, inner: str, size: int) -> str:
    """内部文件的 ETag：ISO 自身 mtime + 内部路径 + 大小。"""
    stamp = int(handle.path.stat().st_mtime_ns)
    return f'"{stamp:x}-{size:x}-{abs(hash(inner)) & 0xffffff:x}"'


def _stream_ranges(reader: eiso.EisoFile, start: int, end: int, size: int):
    """按区间流式吐出字节；``start``/``end`` 为闭区间。"""
    pos = start
    while pos <= end:
        want = min(_CHUNK, end - pos + 1)
        data = reader.read_range(pos, want)
        if not data:
            break
        yield data
        pos += len(data)


def _file_response(request: Request, handle: eiso.IsoHandle,
                   inner: str, size: int) -> Response:
    """ISO 内部文件的 HTTP 响应（Range / ETag / HEAD 全支持）。"""
    reader = handle.open_file(inner)
    if reader is None:
        raise HTTPException(status_code=404, detail="ISO 内部文件不存在")

    headers = {
        "Accept-Ranges": "bytes",
        "ETag": _etag_of(handle, inner, size),
        "Cache-Control": "public, max-age=3600",
        "Last-Modified": formatdate(handle.path.stat().st_mtime, usegmt=True),
    }
    etag = headers["ETag"]
    range_header = request.headers.get("range", "")
    span = _parse_range(range_header, size)
    monitor = transfer_monitor.monitor()
    client = _client_ip(request)
    role = "eiso"
    # 条件请求：客户端带 If-None-Match 且 ETag 命中 → 304（省一次整文件传输）
    inm = request.headers.get("if-none-match", "")
    if inm and (inm.strip() == etag or etag in inm):
        return Response(status_code=304, headers={
            "ETag": etag,
            "Cache-Control": headers["Cache-Control"],
            "Accept-Ranges": "bytes",
        })

    if span is None:
        track = monitor.begin(client, role, inner, size)
        return StreamingResponse(
            _stream_ranges(reader, 0, size - 1, size),
            media_type="application/octet-stream",
            headers={**headers, "Content-Length": str(size)},
            background=BackgroundTask(monitor.finish, track),
        )

    start, end = span
    length = end - start + 1
    track = monitor.begin(client, role, inner, size)
    return StreamingResponse(
        _stream_ranges(reader, start, end, size),
        status_code=206,
        media_type="application/octet-stream",
        headers={
            **headers,
            "Content-Length": str(length),
            "Content-Range": f"bytes {start}-{end}/{size}",
        },
        background=BackgroundTask(monitor.finish, track),
    )


def _iso_response(request: Request, path: Path) -> Response:
    """整块 ISO 的分发（Range 由 FileResponse 处理，与 /media/iso 同一套语义）。"""
    from fastapi.responses import FileResponse

    stat = path.stat()
    headers = {
        "Accept-Ranges": "bytes",
        "ETag": f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"',
        "Cache-Control": "public, max-age=3600",
        "Last-Modified": formatdate(stat.st_mtime, usegmt=True),
    }
    track = transfer_monitor.monitor().begin(
        _client_ip(request), "riso", path.name, stat.st_size)
    return FileResponse(
        str(path), media_type="application/octet-stream", headers=headers,
        background=BackgroundTask(transfer_monitor.monitor().finish, track),
    )


def _index_html(handle: eiso.IsoHandle, ref: eiso.EisoRef, inner: str) -> str:
    """目录索引页：浏览器可直接点开排查，客户端也能从里面拿文件名。"""
    entries = handle.listdir(inner) or []
    rows = []
    for entry in entries:
        child = f"{inner.rstrip('/')}/{entry.name}"
        href = f"/pxe/eiso/id/{ref.iso_id}{child}" if inner != "/" \
            else f"/pxe/eiso/id/{ref.iso_id}/{entry.name}"
        label = entry.name + ("/" if entry.is_dir else "")
        size = "" if entry.is_dir else _human(entry.size)
        rows.append(f'<tr><td><a href="{href}">{label}</a></td>'
                    f'<td class="num">{size}</td></tr>')
    parent = ""
    if inner != "/":
        up = "/" + "/".join(p for p in inner.strip("/").split("/")[:-1] if p)
        parent = f'<p><a href="/pxe/eiso/id/{ref.iso_id}{up}">../</a></p>'
    body = "\n".join(rows) or '<tr><td colspan="2">（空目录）</td></tr>'
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{_INDEX_TITLE}</title><style>"
        "body{font:14px/1.6 monospace;margin:2rem}"
        "table{border-collapse:collapse}td{padding:2px 12px}"
        ".num{text-align:right;color:#666}"
        "</style></head><body>"
        f"<h3>{ref.filename} <small>{inner}</small></h3>"
        f"<p>id={ref.iso_id} · pmd5={ref.pmd5} · "
        f"<a href='/pxe/riso/id/{ref.iso_id}.iso'>整块 ISO</a></p>{parent}"
        f"<table>{body}</table></body></html>"
    )


def _human(num: int) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if num < 1024 or unit == "TiB":
            return f"{num:.0f}{unit}" if unit == "B" else f"{num:.1f}{unit}"
        num /= 1024
    return f"{num:.1f}TiB"


def _open_ref(scheme: str, key: str) -> tuple[eiso.EisoRef, eiso.IsoHandle]:
    """按 ``id`` / ``pmd5`` 两种寻址方式打开 ISO。"""
    if scheme not in ("id", "pmd5"):
        raise HTTPException(status_code=404, detail="未知寻址方式")
    ref = eiso.index().resolve(key)
    if ref is None:
        raise HTTPException(status_code=404, detail="镜像不存在")
    try:
        handle = eiso.index().open(key)
    except Exception as exc:  # noqa: BLE001 - ISO 打不开按 502，别把堆栈漏给客户端
        log.warning("打开 ISO 失败 %s: %s", ref.filename, exc)
        raise HTTPException(status_code=502,
                            detail=f"ISO 打不开：{ref.filename}") from exc
    if handle is None:
        raise HTTPException(status_code=404, detail="镜像不存在")
    return ref, handle


@serve_router.get("/pxe/eiso/{scheme}/{key}/{path:path}")
@serve_router.head("/pxe/eiso/{scheme}/{key}/{path:path}")
async def serve_eiso_file(scheme: str, key: str, path: str,
                          request: Request) -> Response:
    """ISO 内部文件（或目录索引）。"""
    ref, handle = _open_ref(scheme, key)
    inner = eiso.normalize_inner("/" + path)
    if not inner:
        raise HTTPException(status_code=400, detail="非法路径")
    entry = handle.stat(inner)
    if entry is None:
        raise HTTPException(status_code=404, detail="ISO 内部路径不存在")
    if entry.is_dir:
        return Response(_index_html(handle, ref, inner),
                        media_type="text/html; charset=utf-8",
                        headers={"Cache-Control": "no-store, max-age=0"})
    return _file_response(request, handle, inner, entry.size)


@serve_router.get("/pxe/eiso/{scheme}/{key}")
@serve_router.head("/pxe/eiso/{scheme}/{key}")
async def serve_eiso_root(scheme: str, key: str, request: Request) -> Response:
    """ISO 根目录索引。"""
    ref, handle = _open_ref(scheme, key)
    return Response(_index_html(handle, ref, "/"),
                    media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "no-store, max-age=0"})


@serve_router.get("/pxe/riso/{scheme}/{key}.iso")
@serve_router.head("/pxe/riso/{scheme}/{key}.iso")
async def serve_riso(scheme: str, key: str, request: Request) -> Response:
    """整块 ISO（Range 支持，供 ``sanboot http://…`` / ``url=`` 用）。"""
    if scheme not in ("id", "pmd5"):
        raise HTTPException(status_code=404, detail="未知寻址方式")
    path = eiso.index().path_of(key)
    if path is None:
        raise HTTPException(status_code=404, detail="镜像不存在")
    return _iso_response(request, path)
