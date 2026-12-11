"""界面品牌（左上角 logo / 名称 / 标题）API 的回归测试。

覆盖 ``/api/settings/ui`` 的读写、logo 上传 / 删除 / 分发，以及两类拒绝：
非图片扩展名与超限内容。全部用临时 SQLite 库 + 临时品牌目录，不碰真实
``data/brand``。
"""

import io
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import config, storage                          # noqa: E402
from xibmc.api.app import create_app                        # noqa: E402

# 1x1 透明 PNG（最小合法图片，够触发格式校验与落盘）
PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d494844520000000100000001080600000"
    "01f15c4890000000d49444154789c626001000000ffff030000060005"
    "57bfabd40000000049454e44ae426082"
)


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def brand_dir(tmp_path, monkeypatch):
    """把品牌目录指到临时目录，避免污染 data/brand。"""
    target = tmp_path / "brand"
    monkeypatch.setattr(config, "BRAND_DIR", target)
    return target


@pytest.fixture()
def client(temp_db, brand_dir):
    from fastapi.testclient import TestClient
    return TestClient(create_app())


def _upload(client, *, filename="logo.png", content=PNG_1X1):
    return client.post(
        "/api/settings/ui/logo",
        files={"file": (filename, io.BytesIO(content), "image/png")},
    )


# ------------------------- 读取默认值 -------------------------

def test_defaults_when_nothing_saved(client):
    data = client.get("/api/settings/ui").json()
    assert data["ok"] is True
    assert data["name"] == config.BRAND_DEFAULT_NAME
    assert data["title"] == config.BRAND_DEFAULT_TITLE
    assert data["has_logo"] is False
    assert data["logo_url"] == ""


# ------------------------- 标题 / 名称 -------------------------

def test_save_name_and_title(client):
    resp = client.put(
        "/api/settings/ui", json={"name": "机房 A", "title": "机房 A 带外控制台"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "机房 A"
    assert data["title"] == "机房 A 带外控制台"
    # 落库后可再次读到的还是新值
    assert client.get("/api/settings/ui").json()["name"] == "机房 A"


def test_empty_value_falls_back_to_default(client):
    client.put("/api/settings/ui", json={"name": "临时"})
    data = client.put("/api/settings/ui", json={"name": ""}).json()
    assert data["name"] == config.BRAND_DEFAULT_NAME


def test_put_rejects_overlong_value(client):
    resp = client.put("/api/settings/ui", json={"title": "x" * 61})
    assert resp.status_code == 400


def test_put_keeps_unspecified_fields(client):
    client.put("/api/settings/ui", json={"name": "只改名称"})
    data = client.put("/api/settings/ui", json={"title": "只改标题"}).json()
    assert data["name"] == "只改名称"
    assert data["title"] == "只改标题"


# ------------------------- logo 上传 / 删除 / 分发 -------------------------

def test_upload_logo_then_serve_it(client, brand_dir):
    resp = _upload(client)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["has_logo"] is True
    assert data["logo_url"] == "/api/settings/ui/logo"
    assert (brand_dir / "logo.png").is_file()

    served = client.get("/api/settings/ui/logo")
    assert served.status_code == 200
    assert served.content == PNG_1X1
    assert served.headers["content-type"].startswith("image/png")
    # no-store：文件名固定，不禁缓存会让"上传成功但左上角没变"
    assert "no-store" in served.headers["cache-control"]


def test_reupload_replaces_old_logo(client, brand_dir):
    _upload(client, filename="logo.png")
    _upload(client, filename="logo.svg", content=b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    assert (brand_dir / "logo.svg").is_file()
    assert not (brand_dir / "logo.png").exists()
    assert client.get("/api/settings/ui/logo").status_code == 200


def test_delete_logo_restores_default(client, brand_dir):
    _upload(client)
    assert client.delete("/api/settings/ui/logo").json()["has_logo"] is False
    assert not list(brand_dir.glob("logo.*"))
    # 删掉之后分发端要 404，前端据此还原本地默认图标
    assert client.get("/api/settings/ui/logo").status_code == 404


def test_upload_rejects_non_image_suffix(client, brand_dir):
    resp = _upload(client, filename="logo.exe")
    assert resp.status_code == 400
    assert not list(brand_dir.glob("logo.*"))


def test_upload_rejects_oversized_content(client, brand_dir, monkeypatch):
    monkeypatch.setattr(config, "BRAND_LOGO_MAX_BYTES", 16)
    resp = _upload(client, content=PNG_1X1 + b"x" * 64)
    assert resp.status_code == 413
    # 超限必须清理半成品，不能留下截断的图片
    assert not list(brand_dir.glob("logo.*"))


def test_upload_rejects_empty_content(client, brand_dir):
    resp = _upload(client, content=b"")
    assert resp.status_code == 400
    assert not list(brand_dir.glob("logo.*"))


# ------------------------- SPA 入口的标题替换 -------------------------
#
# dist/index.html 里的 <title> 与启动遮罩文字是构建期从 VITE_APP_TITLE 烤进去的，
# 运行期改品牌不会变——每次刷新先看到一遍旧名字。服务端在返回入口时替换掉。

INDEX_HTML = """<!doctype html><html><head>
<title>x_ibmc 批量带外控制台</title>
<meta name="description" content="x_ibmc 批量带外服务器编排系统" />
</head><body>
<div class="loading" id="__app-loading__"><div class="loader"></div>
<div class="title">x_ibmc 批量带外控制台</div></div>
<div id="app"></div>
</body></html>
"""


@pytest.fixture()
def web_dist(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    monkeypatch.setattr(config, "WEB_DIST", dist)
    return dist


def test_index_substitutes_brand_title(client, web_dist):
    client.put("/api/settings/ui", json={"title": "自动化集成平台",
                                        "name": "自动化集成平台"})
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.text
    assert "<title>自动化集成平台</title>" in body
    # 启动遮罩盖在 z-index 9999 上，它的文字也必须跟着换
    assert '<div class="title">自动化集成平台</div>' in body
    assert "x_ibmc 批量带外控制台" not in body
    # 与品牌无关的内容不能被改坏
    assert 'name="description"' in body
    assert '<div id="app">' in body


def test_index_html_path_also_substitutes(client, web_dist):
    client.put("/api/settings/ui", json={"title": "内网管控平台"})
    body = client.get("/index.html").text
    assert "<title>内网管控平台</title>" in body
    assert '<div class="title">内网管控平台</div>' in body


def test_index_falls_back_to_default_title(client, web_dist):
    body = client.get("/").text
    assert f"<title>{config.BRAND_DEFAULT_TITLE}</title>" in body


def test_index_escapes_html_in_title(client, web_dist):
    client.put("/api/settings/ui", json={"title": "<script>alert(1)</script>"})
    body = client.get("/").text
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body


def test_index_route_wins_over_static_mount(client, web_dist):
    """入口必须走替换逻辑，不能被 StaticFiles 的原样文件抢先。"""
    client.put("/api/settings/ui", json={"title": "甲平台"})
    assert "甲平台" in client.get("/").text
    assert "甲平台" not in web_dist.joinpath("index.html").read_text(encoding="utf-8")
