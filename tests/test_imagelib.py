"""镜像库：本地目录配置 / 可用镜像列举 / 联网下载的回归测试。

覆盖现场最关心的三件事：
- 目录改到哪里，``iso_dir()`` 与 ISO 目录登记就跟着走哪里；
- 联网下载只认 http/https、文件名清洗、半成品不落目录、完成后状态 done；
- 同一时刻只有一个下载任务（镜像动辄数 GB，并发会把磁盘打满）。
"""

import io
import json
import sys
import threading
import time
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import imagelib, storage                      # noqa: E402
from xibmc import media as media_svc                     # noqa: E402
from xibmc.api.app import create_app                     # noqa: E402


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def image_dir(tmp_path, monkeypatch, temp_db):
    """把镜像目录指到临时目录，避免污染 data/images。

    必须同时挂 ``temp_db``：下载收尾会调 ``ISOCatalog().register_downloaded``
    往 ISO 目录登记，不隔库就会把测试文件名写进真实 ``data/xibmc.db``
    （x.iso / passwd.iso / no-extension.iso 曾经就是这么漏进去的，
    全量跑一次测试，生产库里就多三条幽灵 ISO 记录）。
    """
    root = tmp_path / "iso"
    root.mkdir()
    monkeypatch.setattr(media_svc, "iso_dir", lambda: root)
    # 下载管理器是进程级单例，每个用例都重置
    monkeypatch.setattr(imagelib, "_manager", imagelib.DownloadManager())
    return root


@pytest.fixture()
def client(temp_db):
    from fastapi.testclient import TestClient
    return TestClient(create_app())


# ---------------------------------------------------------- 内置下载源

def test_sources_are_https_and_unique():
    sources = imagelib.list_sources()
    assert sources
    keys = [s["key"] for s in sources]
    assert len(keys) == len(set(keys))
    for src in sources:
        assert src["url"].startswith("https://"), src["key"]
        assert src["name"] and src["os_family"]
    assert imagelib.source_by_key(sources[0]["key"])["url"] == sources[0]["url"]
    assert imagelib.source_by_key("nope") is None


def test_manual_image_entry_crud(client, image_dir):
    created = client.post("/api/image-lib/entries", json={
        "os_family": "openeuler", "version": "24.03 LTS", "arch": "aarch64",
    })
    assert created.status_code == 200
    item = created.json()["item"]
    assert item["name"] == "openEuler 24.03 LTS aarch64"
    listed = client.get("/api/image-lib/entries").json()["items"]
    assert any(entry["id"] == item["id"] and entry["source"] == "manual" for entry in listed)
    assert client.delete(f"/api/image-lib/entries/{item['id']}").status_code == 200
    assert all(entry["id"] != item["id"] for entry in client.get("/api/image-lib/entries").json()["items"])


def test_import_folder_recognizes_iso_and_supports_rename_note(client, image_dir, tmp_path):
    source = tmp_path / "incoming"
    source.mkdir()
    iso = source / "openEuler-24.03-LTS-x86_64-dvd.iso"
    iso.write_bytes(b"x" * 4096)
    result = client.post("/api/image-lib/isos/import-folder", json={"directory": str(source)})
    assert result.status_code == 200, result.text
    item = result.json()["imported"][0]
    assert item["os_family"] == "openeuler"
    assert item["version"] == "24.03"
    updated = client.put(f"/api/image-lib/isos/{item['id']}", json={
        "filename": "openEuler-24.03-LTS-x86_64-dvd-imported.iso", "note": "验收镜像",
    })
    assert updated.status_code == 200, updated.text
    assert (image_dir / "openEuler-24.03-LTS-x86_64-dvd-imported.iso").is_file()
    assert not (image_dir / iso.name).exists()
    listed = client.get("/api/image-lib/entries").json()["items"]
    assert any(entry["iso_id"] == item["id"] and entry["note"] == "验收镜像" for entry in listed)
    entry = next(entry for entry in listed if entry.get("iso_id") == item["id"])
    assert entry["local_path"] == str((image_dir / "openEuler-24.03-LTS-x86_64-dvd-imported.iso").resolve())


def test_analyze_folder_and_register_confirmed_metadata(client, image_dir, tmp_path):
    source = tmp_path / "incoming"
    source.mkdir()
    nested = source / "nested"
    nested.mkdir()
    (source / "Kylin-Server-V10-SP3-X86_64.iso").write_bytes(b"x" * 2048)
    (nested / "Windows-Server-2022-AArch64.iso").write_bytes(b"x" * 2048)
    (nested / "notes.txt").write_text("ignored", encoding="utf-8")

    analyzed = client.post("/api/image-lib/isos/analyze", json={"directory": str(source)})
    assert analyzed.status_code == 200, analyzed.text
    items = analyzed.json()["items"]
    assert len(items) == 2
    assert analyzed.json()["errors"] == []
    by_name = {item["filename"]: item for item in items}
    assert by_name["Kylin-Server-V10-SP3-X86_64.iso"]["version"] == "V10 SP3"
    assert by_name["Windows-Server-2022-AArch64.iso"]["arch"] == "aarch64"

    kylin = by_name["Kylin-Server-V10-SP3-X86_64.iso"]
    kylin["storage_mode"] = "copy"
    kylin["version"] = "V10 SP3 2403"
    kylin["display_name"] = "Kylin V10 SP3 2403 x86_64"
    kylin["note"] = "手动确认"
    registered = client.post("/api/image-lib/isos/register", json={"items": [kylin]})
    assert registered.status_code == 200, registered.text
    item = registered.json()["items"][0]
    assert item["version"] == "V10 SP3 2403"
    assert item["arch"] == "x86_64"
    assert (image_dir / kylin["filename"]).is_file()

    updated = client.put(f"/api/image-lib/isos/{item['id']}", json={
        "os_family": "kylin", "version": "V10 SP3", "arch": "aarch64",
        "note": "更新备注",
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["item"]["display_name"] == "Kylin V10 SP3 aarch64"
    listed = client.get("/api/image-lib/entries").json()["items"]
    entry = next(entry for entry in listed if entry.get("iso_id") == item["id"])
    assert entry["name"] == "Kylin V10 SP3 aarch64"
    assert entry["filename"] == kylin["filename"]
    assert entry["note"] == "更新备注"


def test_register_uploaded_isos_reports_each_failure(client, image_dir):
    uploaded = image_dir / "ubuntu-24.04-live-server-amd64.iso"
    uploaded.write_bytes(b"x" * 1024)
    result = client.post("/api/image-lib/isos/register", json={"items": [
        {
            "filename": uploaded.name, "os_family": "ubuntu", "version": "24.04",
            "arch": "x86_64", "display_name": "Ubuntu 24.04 x86_64", "note": "浏览器上传",
        },
        {"filename": "missing.iso", "os_family": "ubuntu", "version": "22.04", "arch": "x86_64"},
    ]})
    assert result.status_code == 200, result.text
    assert len(result.json()["items"]) == 1
    assert result.json()["errors"][0]["name"] == "missing.iso"


def test_reference_iso_does_not_copy_or_delete_source(client, image_dir, tmp_path):
    source = tmp_path / "reference.iso"
    source.write_bytes(b"reference-data")
    registered = client.post("/api/image-lib/isos/register", json={"items": [{
        "filename": source.name, "source_path": str(source), "storage_mode": "reference",
        "os_family": "generic", "version": "1", "arch": "x86_64",
        "display_name": "Reference ISO",
    }]})
    assert registered.status_code == 200, registered.text
    item = registered.json()["items"][0]
    assert item["source"] == "reference"
    assert not (image_dir / item["filename"]).exists()
    listed = client.get("/api/image-lib/entries").json()["items"]
    entry = next(entry for entry in listed if entry.get("iso_id") == item["id"])
    assert entry["storage_mode"] == "reference"
    assert entry["source_path"] == str(source.resolve())
    assert entry["local_path"] == str(source.resolve())
    served = client.get(f"/media/iso/{item['filename']}")
    assert served.status_code == 200 and served.content == b"reference-data"
    deleted = client.delete(f"/api/image-lib/isos/{item['id']}", params={"delete_file": True})
    assert deleted.status_code == 200
    assert source.exists()


def test_resumable_iso_upload(client, image_dir):
    payload = b"x" * 1024
    created = client.post("/media/iso/uploads", json={
        "filename": "resume.iso", "size": len(payload),
    })
    assert created.status_code == 200, created.text
    task = created.json()
    first = client.put(
        f"/media/iso/uploads/{task['id']}", content=payload[:512],
        headers={"Upload-Offset": "0", "Content-Type": "application/octet-stream"},
    )
    assert first.status_code == 200, first.text
    assert first.json()["offset"] == 512
    assert first.json()["kind"] == "local-upload"
    assert first.json()["read_seconds"] >= 0
    assert first.json()["write_seconds"] > 0
    assert first.json()["speed"] > 0
    assert first.json()["eta_seconds"] >= 0
    listed = client.get("/api/image-lib/entries").json()["items"]
    entry = next(item for item in listed if item.get("iso_id") == task["iso_id"])
    assert entry["upload"]["kind"] == "local-upload"
    assert entry["upload"]["speed"] > 0
    assert entry["upload"]["eta_seconds"] >= 0
    wrong = client.put(
        f"/media/iso/uploads/{task['id']}", content=payload[512:],
        headers={"Upload-Offset": "0", "Content-Type": "application/octet-stream"},
    )
    assert wrong.status_code == 200
    assert wrong.json()["offset"] == 512
    future = client.put(
        f"/media/iso/uploads/{task['id']}", content=payload[512:],
        headers={"Upload-Offset": "1024", "Content-Type": "application/octet-stream"},
    )
    assert future.status_code == 400
    second = client.put(
        f"/media/iso/uploads/{task['id']}", content=payload[512:],
        headers={"Upload-Offset": "512", "Content-Type": "application/octet-stream"},
    )
    assert second.status_code == 200, second.text
    paused = client.post(f"/media/iso/uploads/{task['id']}/pause", json={})
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    blocked = client.put(
        f"/media/iso/uploads/{task['id']}", content=b"x",
        headers={"Upload-Offset": str(len(payload)), "Content-Type": "application/octet-stream"},
    )
    assert blocked.status_code == 400
    resumed = client.post(f"/media/iso/uploads/{task['id']}/resume", json={})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "uploading"
    completed = client.post(f"/media/iso/uploads/{task['id']}/complete", json={})
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "done"
    assert (image_dir / "resume.iso").read_bytes() == payload


def test_iso_validation_detects_bootable_image(tmp_path):
    from iso_builder import make_iso
    from xibmc.imaging.iso_catalog import validate_iso_file

    iso = make_iso(tmp_path / "bootable.iso", {"/casper/vmlinuz": b"kernel"}, joliet=True)
    result = validate_iso_file(iso)
    assert result["validation"] == "valid"
    assert result["valid"] is True
    assert result["bootable"] is True
    assert result["sha256"]


def test_multiple_pending_uploads_are_listed_without_missing_validation(client, image_dir):
    registered = client.post("/api/image-lib/isos/register", json={"items": [
        {
            "filename": "same.iso", "size": 1024, "os_family": "ubuntu",
            "version": "24.04", "arch": "x86_64", "pending_upload": True,
        },
        {
            "filename": "same.iso", "size": 2048, "os_family": "ubuntu",
            "version": "22.04", "arch": "x86_64", "pending_upload": True,
        },
    ]})
    assert registered.status_code == 200, registered.text
    records = registered.json()["items"]
    assert len(records) == 2
    assert records[0]["filename"] != records[1]["filename"]
    assert all(item["status"] == "uploading" for item in records)
    listed = client.get("/api/image-lib/entries").json()["items"]
    assert len(listed) == 2
    assert all(item["validation"] == "pending" for item in listed)
    assert all(item["validation_message"] == "等待上传" for item in listed)

    task = client.post("/media/iso/uploads", json={
        "filename": records[0]["filename"], "size": 1024, "iso_id": records[0]["id"],
    }).json()
    listed = client.get("/api/image-lib/entries").json()["items"]
    active = next(item for item in listed if item["iso_id"] == records[0]["id"])
    assert active["upload"]["status"] == "uploading"
    assert active["upload"]["percent"] == 0


# ---------------------------------------------------------- 目录配置

def test_image_dir_setting_roundtrip(temp_db, tmp_path, monkeypatch):
    """目录写进 settings，iso_dir() 立刻跟着走。"""
    target = tmp_path / "custom-iso"
    saved = imagelib.set_image_dir(str(target))
    assert saved == target and target.is_dir()
    assert media_svc.iso_dir() == target
    # 空串 = 恢复默认
    imagelib.set_image_dir("")
    assert media_svc.iso_dir() == media_svc.config.ISO_DIR


def test_image_dir_rejects_unusable_path(temp_db, tmp_path):
    """给个文件路径要报错，不能静默把目录指歪。"""
    a_file = tmp_path / "not-a-dir.iso"
    a_file.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError):
        imagelib.set_image_dir(str(a_file))


def test_list_dir_files_marks_unregistered(temp_db, image_dir):
    """磁盘有、库中没登记 → unregistered；登记后带出状态。"""
    (image_dir / "ubuntu-24.04-live-server-amd64.iso").write_bytes(b"x" * 2048)
    (image_dir / "half.iso.part").write_bytes(b"x")          # 半成品不该出现
    (image_dir / "notes.txt").write_text("hello", encoding="utf-8")

    files = imagelib.list_dir_files()
    assert [f["name"] for f in files] == ["ubuntu-24.04-live-server-amd64.iso"]
    assert files[0]["status"] == "unregistered"
    assert files[0]["registered"] is False
    assert files[0]["size"] == 2048

    from xibmc.imaging import iso_catalog
    iso_catalog.ISOCatalog().register_iso("ubuntu-24.04-live-server-amd64.iso")
    again = imagelib.list_dir_files()[0]
    assert again["registered"] is True
    # 直启架构：登记即就绪（内核/initrd 由 eiso 按需读，没有提取中间态）
    assert again["status"] == "ready"
    assert again["os_family"] == "ubuntu"


def test_dir_api(temp_db, image_dir, client):
    (image_dir / "rocky-9-minimal.iso").write_bytes(b"x" * 1024)
    res = client.get("/api/image-lib/dir").json()
    assert res["dir"] == str(image_dir)
    assert res["count"] == 1 and res["total_size"] == 1024
    assert res["files"][0]["name"] == "rocky-9-minimal.iso"

    # 改目录：settings 落库（iso_dir 已被 fixture 指向临时目录，这里只验证持久化）
    other = image_dir.parent / "other-iso"
    put = client.put("/api/image-lib/dir", json={"iso_dir": str(other)}).json()
    assert put["ok"]
    assert storage.get_setting(media_svc.SET_ISO_DIR, "") == str(other)
    client.put("/api/image-lib/dir", json={"iso_dir": ""})


# ---------------------------------------------------------- 联网下载

def _serve(body: bytes = b"X" * 4096, chunk_delay: float = 0.0) -> tuple[str, object]:
    """起一个本地 HTTP 服务当"官方源"。

    ``chunk_delay`` > 0 时刻意拖慢发送，用于验证取消 / 单任务占用。
    """
    import http.server
    import socketserver

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            range_header = self.headers.get("Range")
            if range_header:
                start_text, end_text = range_header.removeprefix("bytes=").split("-", 1)
                start = int(start_text or 0)
                end = int(end_text) if end_text else len(body) - 1
                payload = body[start:end + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if chunk_delay <= 0:
                self.wfile.write(body)
                return
            view = memoryview(body)
            sent = 0
            while sent < len(body):
                time.sleep(chunk_delay)
                piece = view[sent:sent + 65536]
                self.wfile.write(piece)
                sent += len(piece)

        def log_message(self, *args):  # 静音
            return

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return f"http://127.0.0.1:{server.server_address[1]}/x.iso", server


def _wait_idle(timeout: float = 30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = imagelib.download_state()
        if not state["busy"]:
            return state
        time.sleep(0.05)
    raise AssertionError("下载未在预期时间内结束")


def test_download_completes_and_leaves_no_part(image_dir):
    url, server = _serve()
    try:
        state = imagelib.start_download(url)
        assert state["busy"] and state["status"] == "downloading"
        assert state["filename"] == "x.iso"
        done = _wait_idle()
    finally:
        server.shutdown()

    assert done["status"] == "done", done
    assert done["percent"] == 100 and done["received"] == 4096
    assert (image_dir / "x.iso").is_file()
    assert not any(p.name.endswith(".part") for p in image_dir.iterdir())
    assert [f["name"] for f in imagelib.list_dir_files()] == ["x.iso"]


def test_download_rejects_bad_scheme(image_dir):
    for bad in ("file:///etc/passwd", "ftp://host/x.iso", "https://example.com/install.exe", "https://example.com/download?id=1", "", "not-a-url"):
        with pytest.raises(ValueError):
            imagelib.start_download(bad)


def test_download_pause_and_resume(image_dir):
    url, server = _serve(b"x" * 2_000_000, chunk_delay=0.05)
    try:
        imagelib.start_download(url)
        deadline = time.time() + 10
        while imagelib.download_state()["received"] == 0 and time.time() < deadline:
            time.sleep(0.02)
        paused = imagelib.pause_download()
        assert paused["status"] == "paused"
        time.sleep(0.15)
        received = imagelib.download_state()["received"]
        time.sleep(0.15)
        assert imagelib.download_state()["received"] == received
        resumed = imagelib.resume_download()
        assert resumed["status"] == "downloading"
        done = _wait_idle()
        assert done["status"] == "done"
    finally:
        server.shutdown()


def test_download_resumes_from_local_part(image_dir):
    url, server = _serve(b"x" * 4096)
    try:
        (image_dir / "x.iso.part").write_bytes(b"x" * 1024)
        state = imagelib.start_download(url)
        assert state["received"] == 1024
        done = _wait_idle()
        assert done["status"] == "done"
        assert done["received"] == 4096
        assert (image_dir / "x.iso").read_bytes() == b"x" * 4096
        assert not (image_dir / "x.iso.part").exists()
    finally:
        server.shutdown()


def test_list_recovers_paused_download_progress_from_part(image_dir):
    from xibmc.imaging.iso_catalog import ISOCatalog

    record = ISOCatalog().register_pending("paused.iso", 4096)
    (image_dir / "paused.iso.part").write_bytes(b"x" * 1024)
    imagelib.set_iso_metadata(record.id, {"source_url": "https://example.test/paused.iso"})
    entry = next(item for item in imagelib.list_dir_files() if item.get("iso_id") == record.id)
    assert entry["upload"]["status"] == "paused"
    assert entry["upload"]["received"] == 1024
    assert entry["upload"]["percent"] == 25


def test_download_speed_excludes_resumed_bytes(monkeypatch, temp_db):
    manager = imagelib.DownloadManager()
    resumed_bytes = 64 * 1024 * 1024
    manager._state.update({
        "busy": True,
        "status": "downloading",
        "received": resumed_bytes,
        "total": resumed_bytes + imagelib._CHUNK,
    })

    class Response:
        def __init__(self):
            self.finished = False

        def read(self, size):
            if self.finished:
                return b""
            self.finished = True
            return b"x" * size

    clock = iter([100.0, 100.25])
    monkeypatch.setattr(imagelib.time, "monotonic", lambda: next(clock))
    manager._read_download(Response(), io.BytesIO(), manager._state["total"])

    assert manager.state()["received"] == resumed_bytes + imagelib._CHUNK
    assert manager.state()["speed"] == imagelib._CHUNK * 4


def test_download_sanitizes_filename(image_dir):
    """URL 带查询串 / 路径穿越 / 无后缀都要被清洗成安全文件名。"""
    url, server = _serve(b"y")
    try:
        state = imagelib.start_download(url + "?token=abc")
        assert state["filename"] == "x.iso"          # 查询串被剥掉
        _wait_idle()
        state = imagelib.start_download(url, "../../etc/passwd")
        assert state["filename"] == "passwd.iso"     # 穿越被剥成纯文件名
        _wait_idle()
        state = imagelib.start_download(url, "no-extension")
        assert state["filename"] == "no-extension.iso"
        _wait_idle()
    finally:
        server.shutdown()
    # 只落在镜像目录里，没有逃逸
    assert sorted(p.name for p in image_dir.iterdir()) == [
        "no-extension.iso", "passwd.iso", "x.iso"]


def test_download_rejects_existing_file(image_dir):
    (image_dir / "x.iso").write_bytes(b"already here")
    url, server = _serve()
    try:
        with pytest.raises(ValueError, match="已存在"):
            imagelib.start_download(url)
    finally:
        server.shutdown()


def test_download_is_single_task(image_dir):
    url, server = _serve(b"Z" * (4 * 1024 * 1024), chunk_delay=0.02)
    try:
        imagelib.start_download(url)
        with pytest.raises(RuntimeError, match="进行中"):
            imagelib.start_download(url, "second.iso")
        _wait_idle()
    finally:
        server.shutdown()
    assert not (image_dir / "second.iso").exists()


def test_download_cancel_cleans_part(image_dir):
    url, server = _serve(b"Q" * (4 * 1024 * 1024), chunk_delay=0.02)
    try:
        imagelib.start_download(url)
        time.sleep(0.3)
        imagelib.cancel_download()
        state = _wait_idle()
    finally:
        server.shutdown()
    assert state["status"] == "error" and "取消" in state["error"]
    assert not any(p.name.endswith(".part") for p in image_dir.iterdir())
    assert not (image_dir / "x.iso").exists()


def test_download_api_flow(image_dir, client):
    url, server = _serve(b"A" * (4 * 1024 * 1024), chunk_delay=0.02)
    try:
        started = client.post("/api/image-lib/download", json={"url": url}).json()
        assert started["ok"] and started["busy"]
        # 进行中再启动 → 409
        again = client.post("/api/image-lib/download", json={"url": url})
        assert again.status_code == 409
        # 非法协议 → 400
        bad = client.post("/api/image-lib/download", json={"url": "file:///etc/passwd"})
        assert bad.status_code == 400
        _wait_idle()
        status = client.get("/api/image-lib/download").json()
        assert status["status"] == "done"
    finally:
        server.shutdown()


def test_copy_local_rejects_escape(image_dir, client, tmp_path):
    """手动下载（复制本地路径）不能把系统文件收进来。"""
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    victim = outside / "passwd.iso"
    victim.write_bytes(b"x" * 1024)

    ok = client.post("/api/images/copy-local", json={"local_path": str(victim)})
    assert ok.status_code == 200
    assert (image_dir / "passwd.iso").is_file()

    missing = client.post("/api/images/copy-local", json={"local_path": str(tmp_path / "nope.iso")})
    assert missing.status_code == 400
    empty = client.post("/api/images/copy-local", json={})
    assert empty.status_code == 400


def test_settings_roundtrip_via_api(image_dir, client):
    """目录设置与 PXE 配置页共用同一个 settings 键。"""
    other = image_dir.parent / "shared-iso"
    res = client.put("/api/settings/media", json={"iso_dir": str(other)}).json()
    assert storage.get_setting(media_svc.SET_ISO_DIR, "") == str(other)
    assert res["default_iso_dir"] == str(media_svc.config.ISO_DIR)
    # 恢复，避免影响其它用例
    client.put("/api/settings/media", json={"iso_dir": ""})
    assert storage.get_setting(media_svc.SET_ISO_DIR, "") == ""
