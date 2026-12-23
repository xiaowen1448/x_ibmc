import io
import json
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from xibmc import storage, stress_sources


def test_legacy_source_migrates_to_tool_types(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "stress.db")
    monkeypatch.setattr(stress_sources, "_ROOT", tmp_path / "sources")
    monkeypatch.setattr(stress_sources, "_UPLOAD_ROOT", tmp_path / "uploads")
    storage.init_db()
    storage.set_setting("stress.sources", json.dumps([{
        "id": "legacy", "name": "gpu-burn", "type": "local", "location": "D:/private/path",
        "kinds": ["gpu"], "kind_commands": {"gpu": "{tool} -d {duration}"},
    }]))

    source = stress_sources.list_sources()[0]

    assert source["type"] == "folder"
    assert source["kinds"] == ["nvidia_gpu"]
    assert source["kind_commands"]["nvidia_gpu"] == "{tool} -d {duration}"
    assert source["location"] == ""
    assert source["artifact_type"] == "source"


def test_upload_multiple_files_and_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "stress.db")
    monkeypatch.setattr(stress_sources, "_ROOT", tmp_path / "sources")
    monkeypatch.setattr(stress_sources, "_UPLOAD_ROOT", tmp_path / "uploads")
    storage.init_db()

    uploaded = stress_sources.import_uploaded_source("ascend-tool", "files", [
        {"filename": "README.md", "file": io.BytesIO(b"readme")},
        {"filename": "npu-smi", "file": io.BytesIO(b"binary")},
    ], ["ascend_gpu"])
    assert uploaded["file_count"] == 2
    assert uploaded["kinds"] == ["ascend_gpu"]
    assert uploaded["location"] == ""

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("tool/main.c", "int main() { return 0; }")
    archive.seek(0)
    archived = stress_sources.import_uploaded_source("archive-tool", "archive", [
        {"filename": "tool.zip", "file": archive},
    ], ["nvidia_gpu"])
    assert archived["artifact_type"] == "source"
    assert archived["file_count"] == 1


def test_upload_endpoint_accepts_ascend_runfiles(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from xibmc.api.app import create_app

    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "stress-upload.db")
    monkeypatch.setattr(stress_sources, "_ROOT", tmp_path / "sources")
    monkeypatch.setattr(stress_sources, "_UPLOAD_ROOT", tmp_path / "uploads")
    storage.init_db()
    client = TestClient(create_app())
    response = client.post("/api/stress/sources/upload", data={
        "name": "Ascend-mindx-toolbox",
        "type": "files",
        "kinds": "ascend_gpu",
        "relative_paths": "[]",
    }, files=[
        ("files", ("Ascend-mindx-toolbox_26.2.0.1_linux-x86_64.run", b"x86-run", "application/octet-stream")),
        ("files", ("Ascend-mindx-toolbox_26.2.0.1_linux-aarch64.run", b"arm-run", "application/octet-stream")),
    ])
    assert response.status_code == 200, response.text
    assert response.json()["source"]["file_count"] == 2
    assert response.json()["source"]["kinds"] == ["ascend_gpu"]


def test_artifact_detection_uses_file_headers(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "main.c").write_text("int main() { return 0; }", encoding="utf-8")
    assert stress_sources._detect_artifact_type(source) == "source"

    binary = tmp_path / "binary"
    binary.mkdir()
    header = bytearray(b"\x7fELF" + b"\x00" * 60)
    header[5] = 1
    header[18:20] = (0x3E).to_bytes(2, "little")
    (binary / "tool").write_bytes(header)
    assert stress_sources._detect_artifact_type(binary) == "binary"
    assert stress_sources._detect_artifact(binary) == ("binary", ["x86_64"])


def test_url_import_downloads_and_extracts_asynchronously(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "stress.db")
    monkeypatch.setattr(stress_sources, "_ROOT", tmp_path / "sources")
    monkeypatch.setattr(stress_sources, "_UPLOAD_ROOT", tmp_path / "uploads")
    storage.init_db()
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("tool/main.c", "int main() { return 0; }")
    payload = archive.getvalue()

    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        source = stress_sources.import_url_source("url-tool", f"http://127.0.0.1:{server.server_port}/tool.zip", ["nvidia_gpu"])
        for _ in range(50):
            current = next(item for item in stress_sources.list_sources() if item["id"] == source["id"])
            if current["status"] == "success":
                break
            time.sleep(0.1)
        assert current["status"] == "success"
        assert current["available"] is True
        assert current["artifact_type"] == "source"
        assert current["file_count"] == 1
    finally:
        server.shutdown()
