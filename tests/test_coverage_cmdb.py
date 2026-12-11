"""覆盖面与 CMDB 增强的回归测试。

三个子项：

1. **endpoint 文件名从 ``files`` 清单认**（不再硬编码 ``vmlinuz``/``initrd``/
   ``filesystem.squashfs``）——nixos 的内核叫 ``bzImage``、arch 叫
   ``vmlinuz-linux`` + ``initramfs-linux.img``、squashfs 有
   ``airootfs.sfs``/``image.squashfs``/``rootfs.sfs`` 等变体；
2. **anaconda 上报的全部网卡落库**（对齐 Installer 的 ``FillNicInfo``）——
   ``X-Rhn-Provisioning-Mac-N`` 每个头都解析，不再只记第一个 MAC；
3. **只读查询端点**（对齐 Installer ``api.md`` 的 ``GET /sns`` 与
   ``GET /machines?list=ColumnNames``）。

全部用例用临时 SQLite 库与 TestClient，不连真实设备。
"""

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.pxe_local import machines                          # noqa: E402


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


# ------------------------- 网卡清单规整 -------------------------

@pytest.mark.parametrize("raw,expected", [
    ([{"name": "enp1s0", "mac": "9C:E8:95:D8:3C:CC"}],
     [{"name": "enp1s0", "mac": "9c:e8:95:d8:3c:cc"}]),
    # dict 写法
    ({"enp1s0": "9c:e8:95:d8:3c:cc", "enp2s0": "9c-e8-95-d8-3c-dd"},
     [{"name": "enp1s0", "mac": "9c:e8:95:d8:3c:cc"},
      {"name": "enp2s0", "mac": "9c:e8:95:d8:3c:dd"}]),
    # tuple 写法
    ([("enp1s0", "9c:e8:95:d8:3c:cc")], [{"name": "enp1s0", "mac": "9c:e8:95:d8:3c:cc"}]),
])
def test_clean_nics_accepts_common_shapes(raw, expected):
    assert machines._clean_nics(raw) == expected


def test_clean_nics_dedupes_and_drops_junk():
    out = machines._clean_nics([
        {"name": "enp1s0", "mac": "9c:e8:95:d8:3c:cc"},
        {"name": "enp1s0-alias", "mac": "9C-E8-95-D8-3C-CC"},   # 同一块网卡
        {"name": "enp2s0", "mac": ""},                          # 空 MAC
        {"name": "", "mac": "not-a-mac"},                       # 坏 MAC
        "junk",
    ])
    assert out == [{"name": "enp1s0", "mac": "9c:e8:95:d8:3c:cc"}]


def test_clean_nics_empty_inputs():
    assert machines._clean_nics(None) == []
    assert machines._clean_nics([]) == []
    assert machines._clean_nics("nope") == []


# ------------------------- anaconda 头上报的网卡 -------------------------

def test_anaconda_nics_parses_all_headers():
    from xibmc.api.routes import local_pxe

    class _Headers(dict):
        def getlist(self, key):
            value = self.get(key)
            return [value] if value is not None else []

    class _Req:
        headers = _Headers({
            "x-rhn-provisioning-mac-0": "enp61s0f0 9c:e8:95:d8:3c:cc",
            "x-rhn-provisioning-mac-1": "enp61s0f1 9c:e8:95:d8:3c:dd",
            "x-rhn-provisioning-mac-7": "enp179s0f1 9c:e8:95:d8:3c:ee",
        })

    nics = local_pxe._anaconda_nics(_Req())
    assert [n["name"] for n in nics] == ["enp61s0f0", "enp61s0f1", "enp179s0f1"]
    assert nics[0]["mac"] == "9c:e8:95:d8:3c:cc"


def test_anaconda_nics_skips_malformed_headers():
    """上游在这里 strings.Split(ProMac1," ")[1] 不判长度，缺头就 panic。"""
    from xibmc.api.routes import local_pxe

    class _Headers(dict):
        def getlist(self, key):
            value = self.get(key)
            return [value] if value is not None else []

    class _Req:
        headers = _Headers({
            "x-rhn-provisioning-mac-0": "enp61s0f0",            # 只有网卡名
            "x-rhn-provisioning-mac-1": "   ",                  # 空白
            "x-rhn-provisioning-mac-2": "enp1s0 9c:e8:95:d8:3c:cc",
        })

    assert local_pxe._anaconda_nics(_Req()) == [
        {"name": "enp1s0", "mac": "9c:e8:95:d8:3c:cc"}]


def test_anaconda_nics_handles_headers_without_getlist():
    """桩请求只有普通 dict headers 时也不能炸。"""
    from xibmc.api.routes import local_pxe

    class _Req:
        headers = {"x-rhn-provisioning-mac-0": "enp1s0 9c:e8:95:d8:3c:cc"}

    assert local_pxe._anaconda_nics(_Req()) == [
        {"name": "enp1s0", "mac": "9c:e8:95:d8:3c:cc"}]


def test_note_ks_request_persists_all_nics(temp_db):
    storage.upsert_pxe_machine("SN1", {"serial_number": "SN1", "hostname": "h1"})
    machines.registry().note_ks_request(
        "SN1", arch="x86_64", system="Rocky Linux 9",
        nics=[{"name": "enp61s0f0", "mac": "9C:E8:95:D8:3C:CC"},
              {"name": "enp61s0f1", "mac": "9c:e8:95:d8:3c:dd"}])

    row = machines.registry().get("SN1")
    assert row["nics"] == [{"name": "enp61s0f0", "mac": "9c:e8:95:d8:3c:cc"},
                           {"name": "enp61s0f1", "mac": "9c:e8:95:d8:3c:dd"}]
    # 第一个 MAC 仍回填到 mg_nic_mac（应答文件按它选网卡）
    assert row["mg_nic_mac"] == "9c:e8:95:d8:3c:cc"
    assert row["ks_request_count"] == 1


def test_note_ks_request_does_not_overwrite_manual_nics(temp_db):
    storage.upsert_pxe_machine("SN1", {"serial_number": "SN1"})
    machines.registry().note_ks_request("SN1", nics=[{"name": "a", "mac": "9c:e8:95:d8:3c:cc"}])
    machines.registry().note_ks_request("SN1", nics=[{"name": "b", "mac": "9c:e8:95:d8:3c:dd"}])
    row = machines.registry().get("SN1")
    assert row["nics"] == [{"name": "a", "mac": "9c:e8:95:d8:3c:cc"}]
    assert row["ks_request_count"] == 2


def test_note_ks_request_without_nics_still_counts(temp_db):
    storage.upsert_pxe_machine("SN1", {"serial_number": "SN1"})
    machines.registry().note_ks_request("SN1")
    row = machines.registry().get("SN1")
    assert row["ks_request_count"] == 1
    assert row["nics"] in ("", [])


# ------------------------- 只读查询端点 -------------------------

def test_sns_endpoint(client):
    storage.upsert_pxe_machine("SN-B", {"serial_number": "SN-B", "device_label": "b"})
    storage.upsert_pxe_machine("SN-A", {"serial_number": "SN-A", "device_label": "a"})
    r = client.get("/api/pxe-local/sns")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] and body["count"] == 2
    assert sorted(body["serials"]) == ["SN-A", "SN-B"]


def test_sns_endpoint_empty(client):
    body = client.get("/api/pxe-local/sns").json()
    assert body["count"] == 0 and body["serials"] == []


def test_column_names_endpoint(client):
    r = client.get("/api/pxe-local/machines/column-names")
    assert r.status_code == 200
    body = r.json()
    fields = {c["field"] for c in body["columns"]}
    # 关键字段必须在，外部按名字取字段时靠它
    assert {"serial_number", "hostname", "ipmi_ip", "mg_ip", "os_id"} <= fields
    required = {c["field"] for c in body["columns"] if c["required"]}
    assert required == {"serial_number"}
    # 别名表覆盖 Installer 的 Excel 列名写法
    assert body["aliases"].get("serianum") == "serial_number"
    assert body["aliases"].get("machinetagname") == "device_label"


def test_machines_list_exposes_nics(client):
    storage.upsert_pxe_machine("SN1", {
        "serial_number": "SN1", "hostname": "h1",
        "mg_nic_mac": "9c:e8:95:d8:3c:cc",
        "nics_json": '[{"name":"enp1s0","mac":"9c:e8:95:d8:3c:cc"}]',
    })
    body = client.get("/api/pxe-local/machines").json()
    row = next(r for r in body["items"] if r["serial_number"] == "SN1")
    assert row["nics"] == [{"name": "enp1s0", "mac": "9c:e8:95:d8:3c:cc"}]
