"""售后技术支持案例（/api/support）的回归测试。

录入格式五列：日志 / 机型 / 系统版本 / 故障原因 / 解决。
覆盖：建表、录入、查询（关键字 / 机型 / 系统版本筛选与叠加）、详情、
修改（部分字段）、删除、必填与长度校验。用临时 SQLite 库，不碰真实数据。
"""

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402


def _case(**kw):
    base = {
        "log_text": "dmesg: Failed to start snapd.service",
        "machine_model": "Lenovo ThinkSystem SR650 V3",
        "os_version": "Ubuntu 24.04",
        "fault_cause": "snapd 起不来，装机卡住",
        "resolution": "无人值守改走 live-server ISO",
    }
    base.update(kw)
    return base


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def client(temp_db):
    from fastapi.testclient import TestClient
    return TestClient(create_app())


# ------------------------- 录入 -------------------------

def test_create_case(client):
    resp = client.post("/api/support/cases", json=_case())
    assert resp.status_code == 200, resp.text
    item = resp.json()["item"]
    # 五个字段原样落库
    assert item["log_text"] == "dmesg: Failed to start snapd.service"
    assert item["machine_model"] == "Lenovo ThinkSystem SR650 V3"
    assert item["os_version"] == "Ubuntu 24.04"
    assert item["fault_cause"] == "snapd 起不来，装机卡住"
    assert item["resolution"] == "无人值守改走 live-server ISO"
    assert item["id"] and item["created_at"] and item["updated_at"]


def test_create_requires_log_cause_and_resolution(client):
    """日志/故障原因/解决必填；机型与系统版本可空。"""
    payload = _case()
    payload.pop("log_text")
    assert client.post("/api/support/cases", json=payload).status_code == 400
    payload = _case()
    payload["fault_cause"] = "   "
    assert client.post("/api/support/cases", json=payload).status_code == 400
    payload = _case()
    payload["resolution"] = ""
    assert client.post("/api/support/cases", json=payload).status_code == 400
    # 机型/系统版本留空可以
    ok = client.post("/api/support/cases",
                     json=_case(machine_model="", os_version=""))
    assert ok.status_code == 200


def test_create_rejects_overlong_field(client):
    payload = _case(fault_cause="x" * 20_001)
    assert client.post("/api/support/cases", json=payload).status_code == 400


# ------------------------- 查询 -------------------------

def _seed(client, n=3):
    ids = []
    rows = [
        _case(machine_model="Lenovo SR650", os_version="Ubuntu 24.04",
              fault_cause="snapd 起不来"),
        _case(machine_model="Dell R750", os_version="Windows Server 2022",
              log_text="BSOD 0x0000007B", fault_cause="启动项丢了",
              resolution="重建引导"),
        _case(machine_model="Lenovo SR650", os_version="Rocky 9",
              log_text="anaconda: failed to fetch stage2", fault_cause="inst.repo 不可达",
              resolution="改用解包目录树"),
    ]
    for row in rows[:n]:
        ids.append(client.post("/api/support/cases", json=row).json()["item"]["id"])
    return ids


def test_keyword_searches_all_five_columns(client):
    _seed(client)
    # 日志列
    assert client.get("/api/support/cases",
                      params={"keyword": "BSOD"}).json()["total"] == 1
    # 故障原因列
    assert client.get("/api/support/cases",
                      params={"keyword": "stage2"}).json()["total"] == 1
    # 解决列
    assert client.get("/api/support/cases",
                      params={"keyword": "解包目录树"}).json()["total"] == 1
    # 机型列
    assert client.get("/api/support/cases",
                      params={"keyword": "R750"}).json()["total"] == 1
    # 系统版本列
    assert client.get("/api/support/cases",
                      params={"keyword": "Rocky"}).json()["total"] == 1
    # 跨列命中（两条 Lenovo）
    assert client.get("/api/support/cases",
                      params={"keyword": "Lenovo"}).json()["total"] == 2
    # 没命中
    assert client.get("/api/support/cases",
                      params={"keyword": "不存在的关键字"}).json()["total"] == 0


def test_machine_and_os_filters_combine_with_keyword(client):
    _seed(client)
    total = client.get("/api/support/cases",
                       params={"machine_model": "Lenovo SR650"}).json()["total"]
    assert total == 2
    total = client.get("/api/support/cases",
                       params={"machine_model": "Lenovo SR650",
                               "os_version": "Ubuntu 24.04"}).json()["total"]
    assert total == 1
    # 筛选 + 关键字叠加
    total = client.get("/api/support/cases",
                       params={"machine_model": "Lenovo SR650",
                               "keyword": "anaconda"}).json()["total"]
    assert total == 1
    # 条件互相矛盾时为空
    assert client.get("/api/support/cases",
                      params={"machine_model": "Lenovo SR650",
                              "keyword": "BSOD"}).json()["total"] == 0


def test_filters_endpoint_lists_known_values(client):
    _seed(client)
    data = client.get("/api/support/cases/filters").json()
    assert data["machine_model"] == ["Dell R750", "Lenovo SR650"]
    assert data["os_version"] == ["Rocky 9", "Ubuntu 24.04", "Windows Server 2022"]


def test_list_is_ordered_by_updated_at_desc(client):
    ids = _seed(client, 2)
    # 改第一条，把它顶到最前
    client.put(f"/api/support/cases/{ids[0]}", json={"resolution": "最新的"})
    items = client.get("/api/support/cases").json()["items"]
    assert items[0]["id"] == ids[0]


def test_limit_and_offset(client):
    _seed(client, 3)
    page = client.get("/api/support/cases", params={"limit": 2, "offset": 0}).json()
    assert len(page["items"]) == 2 and page["total"] == 3
    page = client.get("/api/support/cases", params={"limit": 2, "offset": 2}).json()
    assert len(page["items"]) == 1
    # 越界 limit 被 Query 校验挡掉（FastAPI 参数校验是 422）
    assert client.get("/api/support/cases", params={"limit": 9999}).status_code == 422
    assert client.get("/api/support/cases", params={"limit": 0}).status_code == 422
    assert client.get("/api/support/cases", params={"offset": -1}).status_code == 422


# ------------------------- 详情 / 修改 / 删除 -------------------------

def test_get_update_delete(client):
    case_id = client.post("/api/support/cases", json=_case()).json()["item"]["id"]

    item = client.get(f"/api/support/cases/{case_id}").json()["item"]
    assert item["fault_cause"] == "snapd 起不来，装机卡住"

    # 部分字段更新：没传的字段保持原值
    updated = client.put(f"/api/support/cases/{case_id}",
                         json={"resolution": "换成内网 apt 镜像"}).json()["item"]
    assert updated["resolution"] == "换成内网 apt 镜像"
    assert updated["fault_cause"] == "snapd 起不来，装机卡住"
    assert updated["machine_model"] == "Lenovo ThinkSystem SR650 V3"

    # 空 payload 拒绝
    assert client.put(f"/api/support/cases/{case_id}", json={}).status_code == 400

    assert client.delete(f"/api/support/cases/{case_id}").status_code == 200
    assert client.get(f"/api/support/cases/{case_id}").status_code == 404
    assert client.delete(f"/api/support/cases/{case_id}").status_code == 404
    assert client.put(f"/api/support/cases/{case_id}",
                      json={"resolution": "x"}).status_code == 404


def test_storage_layer_roundtrip(temp_db):
    """直接过 storage：确认 ORM 之外的查询语义（关键字五列匹配）。"""
    storage.add_support_case(_case())
    storage.add_support_case(_case(machine_model="Dell R750",
                                   log_text="另一条日志",
                                   fault_cause="启动项丢失",
                                   resolution="重建引导"))
    assert storage.list_support_cases()["total"] == 2
    assert storage.list_support_cases(keyword="另一条日志")["total"] == 1
    assert storage.list_support_cases(machine_model="Dell R750")["total"] == 1
    # 关键字命中第一条的故障原因列，机型却不匹配 → 空
    assert storage.list_support_cases(keyword="snapd",
                                      machine_model="Dell R750")["total"] == 0
    assert storage.list_support_cases(keyword="snapd")["total"] == 1
