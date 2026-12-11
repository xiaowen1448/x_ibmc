"""PXE 重构收尾 + 批量装机的回归测试。
覆盖：客户端注册表 / per-client 菜单 / 传输监控 / 后端选择器 /
机器档案导入 / 按序列号渲染应答文件 / 装机完成回调。

全部用例都用临时 SQLite 库与 TestClient，不连真实 BMC、不起真实 DHCP/TFTP，
因此可以在任意环境重复执行（与 tests/test_three_stage.py 那类需要真实服务的
冒烟脚本互补）。
"""

import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage                                    # noqa: E402
from xibmc.api.app import create_app                          # noqa: E402
from xibmc.api.routes import local_pxe                        # noqa: E402
from xibmc.pxe_local import backend, service                  # noqa: E402
from xibmc.pxe_local import client_registry, transfer_monitor  # noqa: E402
from xibmc.pxe_local import machines, profiles                # noqa: E402

@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    """把 storage 指向临时库，避免用例污染 data/xibmc.db。"""
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


@pytest.fixture()
def client(temp_db):
    from fastapi.testclient import TestClient
    return TestClient(create_app())


def _make_client(mac: str, ip: str, boot_count: int = 1) -> None:
    storage.upsert_pxe_client(mac, {
        "ip_address": ip, "group_name": "default", "install_status": "unknown",
        "boot_count": boot_count, "last_boot_at": "2026-11-03T00:00:00+00:00",
    })


# ------------------------- 客户端注册表 API -------------------------

def test_clients_api_full_flow(client):
    _make_client("aa:bb:cc:dd:ee:01", "10.0.0.1")
    _make_client("aa:bb:cc:dd:ee:02", "10.0.0.2")

    listed = client.get("/api/pxe-local/clients").json()
    assert listed["count"] == 2
    assert "default" in listed["groups"]

    updated = client.put("/api/pxe-local/clients/aa:bb:cc:dd:ee:01",
                         json={"group": "lab", "notes": "n1"}).json()
    assert updated["group_name"] == "lab"
    assert updated["notes"] == "n1"
    assert client.get("/api/pxe-local/clients?group=lab").json()["count"] == 1

    assert client.put("/api/pxe-local/clients/aa:bb:cc:dd:ee:01",
                      json={"install_status": "bogus"}).status_code == 400
    assert client.put("/api/pxe-local/clients/aa:bb:cc:dd:ee:01",
                      json={"iso_id": 9999}).status_code == 400
    assert client.put("/api/pxe-local/clients/aa:bb:cc:dd:ee:01",
                      json={"install_status": "installing"}).json()["install_status"] == "installing"

    bulk = client.post("/api/pxe-local/clients/bulk-assign",
                       json={"macs": ["aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"]}).json()
    assert bulk["assigned"] == 2 and bulk["failed"] == []
    assert client.post("/api/pxe-local/clients/bulk-assign",
                       json={"macs": []}).status_code == 400

    assert client.delete("/api/pxe-local/clients/aa:bb:cc:dd:ee:01").json()["deleted"]
    assert client.get("/api/pxe-local/clients").json()["count"] == 1
    assert client.delete("/api/pxe-local/clients/aa:bb:cc:dd:ee:01").status_code == 404


# ------------------------- per-client 菜单 -------------------------

class _FakeRequest:
    """只提供 serve_pxe_menu 用到的 client.host 与 headers。"""

    def __init__(self, host: str) -> None:
        self.client = type("C", (), {"host": host})()
        self.headers = {}


def test_serve_pxe_menu_uses_client_binding(client):
    tpl_id = storage.insert_pxe_menu_template({
        "name": "per-client", "description": "", "is_default": 0,
        "entries_json": '[{"ident":"local","label":"local","group":"",'
                        '"builtin":"local","enabled":true,"order":0}]',
        "global_settings_json": '{"title":"PER-CLIENT-TPL"}',
    })
    _make_client("aa:bb:cc:dd:ee:03", "10.0.0.3")
    assert client_registry.registry().assign_template("aa:bb:cc:dd:ee:03", tpl_id)

    import anyio
    body = anyio.run(local_pxe.serve_pxe_menu, _FakeRequest("10.0.0.3"))
    assert "PER-CLIENT-TPL" in body.body.decode()

    # 未绑定 / 未知 IP 不应拿到该模板
    _make_client("aa:bb:cc:dd:ee:04", "10.0.0.4")
    assert "PER-CLIENT-TPL" not in anyio.run(
        local_pxe.serve_pxe_menu, _FakeRequest("10.0.0.4")).body.decode()
    assert "PER-CLIENT-TPL" not in anyio.run(
        local_pxe.serve_pxe_menu, _FakeRequest("10.0.0.99")).body.decode()


# ------------------------- 传输监控 -------------------------

def test_transfer_monitor_records_http_download(client, tmp_path, monkeypatch):
    root = tmp_path / "images"
    root.mkdir()
    (root / "vmlinuz").write_bytes(b"x" * 4096)
    monkeypatch.setitem(local_pxe._SERVE_ROOTS, "images", lambda: root)

    mon = transfer_monitor.monitor()
    # 监控是进程级单例：别的用例（NFS 读取计量）可能已经写过记录，
    # 这里只关心本次请求产生的变化，不断言全局为空
    before = mon.total_bandwidth()

    resp = client.get("/pxe/images/vmlinuz")
    assert resp.status_code == 200
    assert resp.headers["accept-ranges"] == "bytes"

    after = mon.total_bandwidth()
    assert after["total_requests"] - before["total_requests"] >= 1
    assert after["total_bytes"] - before["total_bytes"] >= 4096

    mine = [r for r in mon.recent(50)
            if r.get("role") == "images" and r.get("path") == "vmlinuz"]
    assert mine
    rec = mine[0]
    assert rec["size"] == 4096 and rec["ok"] and rec["duration"] >= 0

    # 每客户端带宽：窗口内应出现该客户端（TestClient 的来源是 testclient）
    by_client = [r for r in mon.bandwidth_by_client()
                 if r["client"] == "testclient"]
    assert by_client and by_client[0]["bytes"] >= 4096


# ------------------------- NoCloud 可选文件 -------------------------

def test_nocloud_optional_files_stubbed(client, tmp_path, monkeypatch):
    """vendor-data / meta-data / network-config 允许不存在，回空内容而不是 404。

    cloud-init 的 nocloud-net 会依次取这几个文件，缺一个就打一条 404 到访问日志，
    一个节点装机能重复好几轮，把真实错误淹掉。
    """
    root = tmp_path / "unattended"
    root.mkdir()
    (root / "user-data").write_text("#cloud-config\n", encoding="utf-8")
    monkeypatch.setitem(local_pxe._SERVE_ROOTS, "unattended", lambda: root)

    for name in ("vendor-data", "meta-data", "network-config"):
        r = client.get(f"/pxe/unattended/{name}")
        assert r.status_code == 200, name
        assert r.text == ""

    # 已存在的文件照常分发
    assert client.get("/pxe/unattended/user-data").text.startswith("#cloud-config")
    # 其它缺失文件仍是 404
    assert client.get("/pxe/unattended/autoinstall.yaml").status_code == 404
    assert client.get("/pxe/unattended/vendor-data/extra").status_code == 404

    # 连 user-data 都没放：无人值守文件缺失是真配置问题，不能伪装成 200
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setitem(local_pxe._SERVE_ROOTS, "unattended", lambda: empty)
    assert client.get("/pxe/unattended/vendor-data").status_code == 404


# ------------------------- 后端选择器 -------------------------

def test_backend_selector(temp_db):
    assert backend.active_kind() == "local"

    local = backend.select_backend()
    assert local.kind == "local"
    assert local.engine is service.local_manager()

    with pytest.raises(ValueError):
        backend.set_backend("bogus")
    assert backend.set_backend("local") == "local"


# ------------------------- 批量装机：机器档案 -------------------------

def test_machine_registry_import_and_validation(temp_db):
    reg = machines.registry()
    result = reg.import_rows([
        {"设备标签": "HN1-001", "序列号": "SN001", "主机名": "node1", "业务IP": "10.102.0.1",
         "业务网卡MAC": "9C:E8:95:D8:3C:CC", "os_id": "rocky-9"},
        {"设备标签": "HN1-002", "序列号": "SN002", "主机名": "node2", "业务IP": "10.102.0.2"},
        {"设备标签": "HN1-003", "主机名": "node3"},                      # 缺序列号
        {"序列号": "SN004", "业务IP": "999.1.1.1", "主机名": "bad_host!"},  # 坏 IP + 坏主机名
        {"序列号": "SN001", "主机名": "dup"},                            # 表内重复
        {},                                                              # 空行
        {"序列号": "SN005", "业务网卡MAC": "aa-bb-cc-dd-ee-05"},           # MAC 归一化
    ])
    assert result["imported"] == 3
    assert result["updated"] == 0
    assert len(result["skipped"]) == 3   # 空行不计入
    reasons = "；".join(err for s in result["skipped"] for err in s["errors"])
    assert "缺少序列号" in reasons and "不是合法 IP" in reasons and "重复" in reasons

    # MAC 归一到冒号形式，才能和 DHCP 观测到的 MAC 对上
    assert reg.get("SN005")["mg_nic_mac"] == "aa:bb:cc:dd:ee:05"
    # device_label 缺省用序列号，避免唯一约束把多台空标签机器判成重复
    assert reg.get("SN002")["device_label"] == "HN1-002"
    reg.import_rows([{"序列号": "SN-NOLABEL", "主机名": "n"}])
    assert reg.get("SN-NOLABEL")["device_label"] == "SN-NOLABEL"

    # 二次导入同一行 → 更新
    again = reg.import_rows([{"序列号": "SN001", "主机名": "node1-renamed"}])
    assert again["imported"] == 0 and again["updated"] == 1
    assert reg.get("SN001")["hostname"] == "node1-renamed"

    # 状态机
    assert reg.set_status("SN001", "installing", "raid")["install_status"] == "installing"
    with pytest.raises(ValueError):
        reg.set_status("SN001", "bogus")
    assert reg.counts()["installing"] == 1

    # Excel 模板 / 导出 / 回环
    import io
    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(reg.export_template())).active
    header = [c.value for c in ws[1]]
    assert "序列号" in header and "业务IP" in header
    rows_back = [dict(zip(header, r)) for r in
                 openpyxl.load_workbook(io.BytesIO(reg.export_rows())).active
                 .iter_rows(min_row=2, values_only=True)]
    loop = reg.import_rows(rows_back)
    assert loop["skipped"] == [] and loop["updated"] == 4   # 含上面新增的无标签机器


def test_machines_api_flow(client):
    assert client.post("/api/pxe-local/machines",
                       json={"serial_number": "SN001", "hostname": "node1",
                             "mg_ip": "10.102.0.1", "os_id": "rocky-9"}).status_code == 200
    # 重复序列号 → 409
    assert client.post("/api/pxe-local/machines",
                       json={"serial_number": "SN001"}).status_code == 409
    # 非法字段 → 400
    assert client.put("/api/pxe-local/machines/SN001",
                      json={"mg_ip": "1.2.3"}).status_code == 400
    assert client.put("/api/pxe-local/machines/SN001",
                      json={"install_status": "weird"}).status_code == 400
    # RAID 规格可以直接传结构
    row = client.put("/api/pxe-local/machines/SN001",
                     json={"raid_spec": {"level": "raid5", "drives": ["0:0", "0:1"]}}).json()
    assert row["raid_spec"] == {"level": "raid5", "drives": ["0:0", "0:1"]}
    assert client.get("/api/pxe-local/machines/SN001").json()["hostname"] == "node1"
    assert client.get("/api/pxe-local/machines?status=pending").json()["count"] == 1
    assert client.get("/api/pxe-local/machines/NOPE").status_code == 404
    assert client.get("/api/pxe-local/machines/template.xlsx").status_code == 200
    assert client.get("/api/pxe-local/machines/export.xlsx").status_code == 200
    assert client.delete("/api/pxe-local/machines/SN001").json()["deleted"] == "SN001"
    assert client.delete("/api/pxe-local/machines/SN001").status_code == 404


def test_pxe_file_upload(client, tmp_path, monkeypatch):
    """soft / unattended / images 三个角色都能上传并被客户端下载。"""
    soft_root = tmp_path / "images" / "soft"
    monkeypatch.setattr(local_pxe.pxe_local, "IMAGES_ROOT", tmp_path / "images")
    monkeypatch.setitem(local_pxe._SERVE_ROOTS, "soft", lambda: soft_root)
    monkeypatch.setitem(local_pxe._SERVE_ROOTS, "images", lambda: tmp_path / "images")

    r = client.post("/api/pxe-local/files/soft",
                    files={"file": ("arcconf", b"BINARY" * 64)})
    assert r.status_code == 200
    assert r.json()["url"] == "/pxe/soft/arcconf"
    assert client.get("/pxe/soft/arcconf").content == b"BINARY" * 64

    # 同名避让
    again = client.post("/api/pxe-local/files/soft",
                        files={"file": ("arcconf", b"OTHER")})
    assert again.json()["name"] == "arcconf_1"

    # 安全：未知角色 / 路径穿越 / 空文件名
    assert client.post("/api/pxe-local/files/etc",
                       files={"file": ("x", b"y")}).status_code == 400
    assert client.post("/api/pxe-local/files/soft",
                       files={"file": ("../evil.sh", b"y")}).status_code == 400


# ------------------------- 批量装机：应答文件与回调 -------------------------

SN1 = "210200A00QH19700xxx1"
SN2 = "210200A00QH19700xxx2"
H1 = {"X-System-Serial-Number": SN1, "X-Anaconda-Architecture": "x86_64",
      "X-Anaconda-System-Release": "Rocky Linux",
      "X-Rhn-Provisioning-Mac-0": "enp61s0f0 9C:E8:95:D8:3C:CC"}


def _make_machines() -> None:
    storage.upsert_pxe_machine(SN1, {
        "device_label": "HN1-001", "hostname": "HN1-XX-ComCVK-001",
        "mg_ip": "10.102.0.1", "mg_mask": "255.255.255.0", "mg_gw": "10.102.0.254",
        "dns": "114.114.114.114", "mg_nic_mac": "9C:E8:95:D8:3C:CC",
        "os_id": "rocky-9",
        "raid_spec_json": {"level": "raid5", "drives": ["0:0", "0:1", "0:2"]},
    })
    storage.upsert_pxe_machine(SN2, {
        "device_label": "HN1-002", "hostname": "HN1-XX-ComCVK-002",
        "mg_ip": "10.102.0.2", "mg_mask": "255.255.255.0", "mg_gw": "10.102.0.254",
        "mg_nic_mac": "9C:E8:95:D8:3C:CD", "os_id": "ubuntu-24.04",
    })


def test_kickstart_rendered_per_machine(client, temp_db):
    _make_machines()
    r = client.get("/pxe/ks", headers=H1)
    assert r.status_code == 200
    assert r.headers["x-xibmc-serial"] == SN1
    ks = r.text
    # 机器专属的 hostname / 静态 IP / DNS
    assert "--hostname=HN1-XX-ComCVK-001" in ks
    assert "--ip=10.102.0.1" in ks
    assert "--gateway=10.102.0.254" in ks
    assert "--nameserver=114.114.114.114" in ks
    # 真 crypt 哈希（旧实现是 sha512 hex，anaconda 校验不过）
    assert "$6$" in ks
    # %post 里带序列号回呼，装完才能把状态置成 installed
    assert "/pxe/install-done" in ks and "product_serial" in ks
    # 请求被记账
    assert storage.get_pxe_machine(SN1)["ks_request_count"] == 1


def test_autoinstall_and_preseed_per_machine(client, temp_db):
    _make_machines()
    storage.upsert_pxe_machine("SN-DEB", {"device_label": "D1", "hostname": "debnode",
                                          "mg_ip": "10.102.0.9", "os_id": "debian-12"})
    ud = client.get("/pxe/user-data",
                    headers={"X-System-Serial-Number": SN2})
    assert ud.status_code == 200
    assert "HN1-XX-ComCVK-002" in ud.text and "10.102.0.2" in ud.text
    assert "$6$" in ud.text

    ps = client.get("/pxe/preseed.cfg", headers={"X-System-Serial-Number": "SN-DEB"})
    assert ps.status_code == 200
    # preseed 不写 hostname 会让 debian-installer 停在交互提问上
    assert "d-i netcfg/get_hostname string debnode" in ps.text
    assert "10.102.0.9" in ps.text


def test_answer_file_requires_registered_serial(client, temp_db):
    _make_machines()
    r = client.get("/pxe/ks", headers={"X-System-Serial-Number": "NOT-REGISTERED"})
    assert r.status_code == 404
    assert "机器档案" in r.json()["detail"]
    # 没带头时可以用 ?sn= / ?mac= 兜底（iPXE 阶段已知 MAC）
    assert client.get(f"/pxe/ks?sn={SN1}").status_code == 200
    assert client.get("/pxe/user-data?mac=9c:e8:95:d8:3c:cd").status_code == 200
    assert client.get("/pxe/user-data",
                      headers={"X-Rhn-Provisioning-Mac-0": "enp1s0 9c:e8:95:d8:3c:cd"}
                      ).status_code == 200


def test_install_done_callback(client, temp_db):
    _make_machines()
    ok = client.post("/pxe/install-done", headers={"X-System-Serial-Number": SN1},
                     json={"status": "installed"})
    assert ok.json() == {"ok": True, "serial": SN1, "status": "installed"}
    assert storage.get_pxe_machine(SN1)["install_status"] == "installed"

    bad = client.post("/pxe/install-done", headers={"X-System-Serial-Number": SN2},
                      json={"status": "failed", "message": "disk error"})
    assert bad.json()["status"] == "failed"
    row = storage.get_pxe_machine(SN2)
    assert row["install_status"] == "failed" and row["last_error"] == "disk error"

    assert client.post("/pxe/install-done", json={}).status_code == 400
    assert client.post("/pxe/install-done",
                       headers={"X-System-Serial-Number": "NOPE"}).json()["ok"] is False

    # 有 MAC 的机器同步到客户端注册表
    storage.upsert_pxe_client("9c:e8:95:d8:3c:cc", {"ip_address": "10.102.0.1"})
    client.post("/pxe/install-done", headers={"X-System-Serial-Number": SN1},
                json={"status": "installed"})
    assert client_registry.registry().get("9c:e8:95:d8:3c:cc")["install_status"] == "installed"


def test_menu_install_entry_sends_serial(client, temp_db, iso_dir):
    """绑 ISO 且档案里登记了该机器 → 菜单带 inst.ks + sendmac/sendsn。"""
    from tests.iso_builder import make_iso

    _make_machines()
    # 直启架构下条目要打开 ISO 现场探测引导文件，先造一个真的
    make_iso(iso_dir / "rocky-9.iso",
             {"/images/pxeboot/vmlinuz": b"MZ" + b"K" * 100,
              "/images/pxeboot/initrd.img": b"I" + b"N" * 40,
              "/.treeinfo": b"[general]\n"}, joliet=True)
    iso_id = storage.insert_pxe_iso({
        "filename": "rocky-9.iso", "display_name": "Rocky Linux 9", "os_family": "rocky",
        "os_variant": "rocky", "version": "9", "arch": "x86_64", "size_bytes": 1024,
        "source": "test", "boot_strategy": "http-dir", "extracted_dir": "rocky",
        "status": "ready",
    })
    # 直接写库而不是 observe()：注册表是进程级单例，30s 节流会吞掉重复观测
    storage.upsert_pxe_client("9c:e8:95:d8:3c:cc", {"ip_address": "10.102.0.1"})
    assert client_registry.registry().assign_iso("9c:e8:95:d8:3c:cc", iso_id)

    import anyio

    class _Req:
        class client:
            host = "10.102.0.1"
        headers = {}

    body = anyio.run(local_pxe.serve_pxe_menu, _Req()).body.decode()
    assert "inst.ks=" in body
    assert "inst.ks.sendmac" in body and "inst.ks.sendsn" in body
    assert "/pxe/ks?mac=9c:e8:95:d8:3c:cc" in body


# ------------------------- 批量装机：RAID 与网络方案 -------------------------

def test_raid_plan_validation_and_pre_script():
    from xibmc.pxe_local import raid

    plan = raid.RaidPlan.from_dict({"level": "raid5", "drives": ["0:0", "0:1", "0:2"],
                                    "tool": "storcli"})
    assert plan.validate() == []
    assert plan.normalize_level() == "raid5"

    body = raid.render_pre_script(plan)
    # 幂等 + 控制器自动探测 + 建卷 + 重扫总线，缺一不可
    assert "has_logical" in body and "detect_controller" in body
    assert "add vd type=RAID5 drives=0:0,0:1,0:2" in body
    assert "scsi_host" in body
    # 非交互：不能有 read/prompt 之类会卡住无人值守的东西
    assert "read -p" not in body and "read -t" not in body

    # 每种 CLI 都能生成语法正确的 bash
    for tool in ("storcli", "perccli", "arcconf", "megacli", "hpssacli", "auto"):
        one = raid.RaidPlan.from_dict({"level": "raid1", "drives": ["0:0", "0:1"],
                                       "tool": tool})
        assert raid.render_pre_script(one), tool

    # 非法方案：显式报错并退出，而不是静默跳过（装到一半才发现更糟）
    bad = raid.render_pre_script(raid.RaidPlan.from_dict(
        {"level": "raid7", "drives": ["0:0"]}))
    assert "RAID 方案无效" in bad and "exit 1" in bad
    few = raid.render_pre_script(raid.RaidPlan.from_dict(
        {"level": "raid5", "drives": ["0:0", "0:1"]}))
    assert "至少需要 3 块成员盘" in few

    # 带外规格：转成适配器的 RaidSpec
    spec = raid.RaidPlan.from_dict(
        {"level": "raid5", "drives": ["0:0", "0:1", "0:2"], "controller": "c0",
         "write_cache": "WB"}).to_adapter_spec()
    assert spec.level == "raid5" and spec.drives == ["0:0", "0:1", "0:2"]
    assert spec.write_cache_policy == "WriteBackWithBBU"
    with pytest.raises(ValueError):
        raid.RaidPlan.from_dict({"level": "raid5", "drives": ["0:0"]}).to_adapter_spec()


def test_raid_and_network_templates(client, temp_db):
    for i in (1, 2, 3):
        client.post("/api/pxe-local/machines", json={
            "serial_number": f"SN{i}", "hostname": f"node{i}",
            "mg_ip": f"10.102.0.{i}", "os_id": "rocky-9"})

    # 全局默认值：密码不明文回显
    saved = client.put("/api/pxe-local/provision/defaults",
                       json={"admin_password": "S3cret!Pass", "dns": "114.114.114.114"})
    assert saved.json()["defaults"]["has_admin_password"] is True
    assert "admin_password" not in saved.json()["defaults"]

    # RAID 方案校验 / 预览
    ok = client.post("/api/pxe-local/raid/validate",
                     json={"level": "raid5", "drives": ["0:0", "0:1", "0:2"]})
    assert ok.json()["ok"] is True
    bad = client.post("/api/pxe-local/raid/validate", json={"level": "raid5", "drives": ["0:0"]})
    assert bad.json()["ok"] is False and bad.json()["errors"]
    prev = client.post("/api/pxe-local/raid/preview",
                       json={"level": "raid5", "drives": ["0:0", "0:1", "0:2"],
                             "tool": "storcli"})
    assert "add vd type=RAID5" in prev.json()["pre_script"]

    # 批量套用 RAID + 网络模板（一个机柜同规格机器只填一次）
    batch = client.post("/api/pxe-local/machines/batch-update", json={
        "serials": ["SN1", "SN2", "SN3"],
        "patch": {"raid_spec": {"level": "raid5", "drives": ["0:0", "0:1", "0:2"]},
                  "network": {"mask": "255.255.255.0", "gw": "10.102.0.254"}}})
    assert batch.json()["updated"] == 3 and batch.json()["failed"] == []
    row = client.get("/api/pxe-local/machines/SN2").json()
    assert row["raid_spec"]["level"] == "raid5" and row["network"]["gw"] == "10.102.0.254"
    # 逐台的 IP 不被模板覆盖
    assert row["mg_ip"] == "10.102.0.2"
    # 非法值在该台失败，不影响其它台
    part = client.post("/api/pxe-local/machines/batch-update",
                       json={"serials": ["SN1"], "patch": {"mg_ip": "bad"}})
    assert part.json()["updated"] == 0 and part.json()["failed"]
    assert client.post("/api/pxe-local/machines/batch-update",
                       json={"serials": ["SN1"], "patch": {}}).status_code == 400

    # 应答文件里带上 %pre RAID 段（且位于 %packages 之前）
    ks = client.get("/pxe/ks", headers={"X-System-Serial-Number": "SN1"}).text
    assert "%pre" in ks and "add vd type=RAID5" in ks
    assert ks.index("%pre") < ks.index("%packages")
    assert "--ip=10.102.0.1" in ks and "--gateway=10.102.0.254" in ks
    assert "$6$" in ks


# ------------------------- 镜像分发配置（分发三件套 + 就绪检查） -------------------------

def test_iso_dist_bundle(client, temp_db, iso_dir):
    """每个分发源都要给出 kernel/initrd、安装源地址，并做磁盘就绪检查。

    直启架构下三件套全部走 eiso 按需读：``dist.kernel`` 是
    ``/pxe/eiso/id/<n>/<ISO 内路径>``，``repo`` 指向 eiso 根
    （anaconda 按需读 Packages/repodata），不再有 ``pxe/images`` 提取物。
    """
    from tests.iso_builder import make_iso

    treeinfo = b"[general]" + bytes([10])
    rhel = {"/images/pxeboot/vmlinuz": b"MZ" + b"K" * 64,
            "/images/pxeboot/initrd.img": b"I" + b"N" * 32,
            "/.treeinfo": treeinfo}
    ubuntu = {"/casper/vmlinuz": b"MZ" + b"U" * 64,
              "/casper/initrd": b"I" + b"N" * 32}
    windows = {"/bootmgr": b"m", "/bootmgr.efi": b"e",
               "/boot/bcd": b"b", "/boot/boot.sdi": b"s",
               "/sources/boot.wim": b"MSWIM" + b"W" * 64}
    make_iso(iso_dir / "rocky-9.iso", rhel, joliet=True)
    make_iso(iso_dir / "ubuntu-24.04.iso", ubuntu, joliet=True)
    make_iso(iso_dir / "windows-10.iso", windows, joliet=True)
    # debian：只有库记录、磁盘上没有 ISO → 未就绪
    ids = {}
    for fam, strat, filename in (("rocky", "http-dir", "rocky-9.iso"),
                                 ("ubuntu", "full-iso", "ubuntu-24.04.iso"),
                                 ("windows", "wimboot", "windows-10.iso")):
        ids[fam] = storage.insert_pxe_iso({
            "filename": filename, "display_name": fam, "os_family": fam,
            "os_variant": fam, "version": "1", "arch": "x86_64", "size_bytes": 1024,
            "source": "test", "boot_strategy": strat, "extracted_dir": "",
            "status": "ready"})
    storage.insert_pxe_iso({
        "filename": "debian-12.iso", "display_name": "Debian", "os_family": "debian",
        "os_variant": "debian", "version": "12", "arch": "x86_64", "size_bytes": 1024,
        "source": "test", "boot_strategy": "http-dir", "extracted_dir": "",
        "status": "ready"})

    d = client.get("/api/pxe-local/isos").json()
    by_name = {i["filename"]: i for i in d["items"]}

    rocky = by_name["rocky-9.iso"]["dist"]
    assert rocky["kernel"] == "/pxe/eiso/id/1/images/pxeboot/vmlinuz"
    assert rocky["initrd"] == "/pxe/eiso/id/1/images/pxeboot/initrd.img"
    assert rocky["repo"] == "/pxe/eiso/id/1/"          # inst.repo 用 ISO 内部目录
    assert rocky["files_ready"] is True
    assert "/pxe/images/" not in rocky["kernel"]
    assert "/pxe/tree/" not in rocky["repo"]

    ubuntu_dist = by_name["ubuntu-24.04.iso"]["dist"]
    # Ubuntu：安装源是整块 ISO 的 riso 地址（casper 自己挂）
    assert ubuntu_dist["repo"] == "/pxe/riso/id/2.iso"
    assert ubuntu_dist["kernel"] == "/pxe/eiso/id/2/casper/vmlinuz"
    assert ubuntu_dist["files_ready"] is True

    win = by_name["windows-10.iso"]["dist"]
    assert win["kernel"] == "/pxe/eiso/id/3/bootmgr"
    assert win["repo"] == "/pxe/eiso/id/3/sources/boot.wim"
    assert win["files_ready"] is True

    deb = by_name["debian-12.iso"]["dist"]
    assert deb["files_ready"] is False and deb["missing_files"] == ["iso"]

    # 默认分发镜像：存 settings，跨浏览器共享
    assert client.put("/api/pxe-local/config",
                      json={"default_iso_id": str(ids["rocky"])}).json()[
        "saved"]["default_iso_id"]
    d2 = client.get("/api/pxe-local/isos").json()
    flags = {i["filename"]: i["is_default"] for i in d2["items"]}
    assert flags["rocky-9.iso"] is True and flags["ubuntu-24.04.iso"] is False
    assert client.put("/api/pxe-local/config",
                      json={"default_iso_id": ""}).json()["saved"]["default_iso_id"] == ""
    assert all(i["is_default"] is False for i in
               client.get("/api/pxe-local/isos").json()["items"])

# ------------------------- 批量装机：编排与 netboot.xyz 接线 -------------------------
def _make_mock_bmc_and_machine(raid: bool = True):
    bmc = storage.add_bmc({"name": "mock-1", "host": "10.101.0.1", "vendor": "mock",
                           "username": "admin", "password": "x", "port": 443})
    rec = storage.list_bmcs()[-1]
    spec = {"level": "raid5", "drives": ["0:0", "0:1", "0:2"], "tool": "storcli"} if raid else {}
    storage.upsert_pxe_machine("SN-PROV", {
        "device_label": "P1", "hostname": "node-prov", "mg_ip": "10.102.0.9",
        "mg_mask": "255.255.255.0", "mg_gw": "10.102.0.254", "os_id": "rocky-9",
        "mg_nic_mac": "9c:e8:95:d8:3c:cc", "raid_spec_json": spec, "bmc_id": bmc["id"]})
    return rec["id"]


def test_provision_op_state_machine(temp_db):
    """编排 op：带外建 RAID → PXE 引导 → 重启 → 等回调 → 恢复硬盘启动。"""
    import asyncio
    from xibmc import provision, registry as adapter_registry

    bmc_id = _make_mock_bmc_and_machine()
    rec = storage.get_bmc(bmc_id)
    adapter = adapter_registry.build(rec, "x")

    async def run(params):
        async with adapter:
            return await provision.build_op(params)(adapter)

    # 1) 没有回调 → 超时，机器置 failed 并给出可操作的提示
    try:
        asyncio.run(run({"serial": "SN-PROV", "bmc_id": bmc_id, "timeout_seconds": 2}))
        raise AssertionError("应当超时")
    except TimeoutError as exc:
        assert "客户端与监控" in str(exc)
    row = storage.get_pxe_machine("SN-PROV")
    assert row["install_status"] == "failed" and row["stage"] == "timeout"

    # 2) 回调后重跑 → 成功，且不再重复建 RAID（终态保护）
    machines.registry().set_status("SN-PROV", "installed", stage="install-done")
    res = asyncio.run(run({"serial": "SN-PROV", "bmc_id": bmc_id, "timeout_seconds": 30}))
    assert res["phase"] == "installed" and res["raid"] == "created"
    assert res["boot"] == "pxe (once)" and res["boot_restored"] is True
    assert storage.get_pxe_machine("SN-PROV")["install_status"] == "installed"


def test_machine_terminal_status_not_overwritten(temp_db):
    """终态（installed/failed）不被中间态覆盖，否则任务永远等不到回调。"""
    reg = machines.registry()
    reg.import_rows([{"序列号": "SN-T", "主机名": "t", "os_id": "rocky-9"}])
    reg.set_status("SN-T", "installed")
    reg.set_status("SN-T", "raid_ok")          # 应被忽略
    assert reg.get("SN-T")["install_status"] == "installed"
    reg.set_status("SN-T", "installing")       # 应被忽略
    assert reg.get("SN-T")["install_status"] == "installed"
    reg.set_status("SN-T", "pending")          # 显式重装允许
    assert reg.get("SN-T")["install_status"] == "pending"


def test_provision_jobs_api(client):
    bmc_id = _make_mock_bmc_and_machine()
    r = client.post("/api/pxe-local/provision/jobs",
                    json={"serials": ["SN-PROV"], "timeout_minutes": 1})
    d = r.json()
    assert r.status_code == 200 and d["submitted"] == 1 and d["failed"] == []
    assert d["tasks"][0]["targets"] == [bmc_id]
    assert storage.get_pxe_machine("SN-PROV")["install_status"] in ("pending", "installing")

    assert client.get("/api/pxe-local/provision/jobs").json()["count"] >= 1
    st = client.get("/api/pxe-local/provision/status").json()
    assert st["total"] >= 1 and "counts" in st and "tasks" in st

    assert client.post("/api/pxe-local/provision/jobs",
                       json={"serials": []}).status_code == 400
    assert client.post("/api/pxe-local/provision/jobs",
                       json={"serials": ["NOPE"]}).json()["failed"]
    assert client.post("/api/pxe-local/provision/jobs",
                       json={"serials": ["SN-PROV"], "timeout_minutes": "x"}).status_code == 400


# ------------------------- 密码哈希（真 glibc SHA-512 crypt） -------------------------

def test_password_hash_is_real_crypt():
    """旧实现是 sha512(salt+pw).hexdigest()，拼成假 $6$ 串，装机后登不进去。"""
    import shutil
    import subprocess
    from xibmc.passhash import sha512_crypt

    for pw in ("Admin@123", "x", "p@ssw0rd!", "a" * 95):
        salt = "abcdefghijklmnop"
        mine = sha512_crypt(pw, salt)
        assert mine.startswith("$6$" + salt + "$")
        assert len(mine.split("$")[-1]) == 86
        openssl = shutil.which("openssl")
        if not openssl:
            continue
        ref = subprocess.run([openssl, "passwd", "-6", "-salt", salt, pw],
                             capture_output=True, text=True).stdout.strip()
        if ref:
            assert mine == ref, f"{pw!r}: {mine} != {ref}"

    # 随机盐每次不同
    assert sha512_crypt("same") != sha512_crypt("same")
