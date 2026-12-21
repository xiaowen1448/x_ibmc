"""SQLite 存储层。

这是全系统唯一的持久化访问点：MVP 用 SQLite 零部署；
规模化时替换为 PostgreSQL/MySQL 只需改这一层。
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from contextlib import contextmanager

from .config import DB_PATH
from . import crypto

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bmcs (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    host         TEXT NOT NULL,
    vendor       TEXT NOT NULL,
    username     TEXT DEFAULT '',
    password_enc TEXT DEFAULT '',
    port         INTEGER,
    tags         TEXT DEFAULT '[]',
    created_at   TEXT,
    last_seen    TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
    id         TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,
    status     TEXT NOT NULL,
    targets    TEXT DEFAULT '[]',
    params     TEXT DEFAULT '{}',
    message    TEXT DEFAULT '',
    result     TEXT DEFAULT '',
    progress   INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS stress_runs (
    id           TEXT PRIMARY KEY,
    host_id      TEXT DEFAULT '',
    hostname     TEXT DEFAULT '',
    status       TEXT DEFAULT 'pending',
    params_json  TEXT DEFAULT '{}',
    payload_json TEXT DEFAULT '{}',
    logs_json    TEXT DEFAULT '[]',
    metrics_json TEXT DEFAULT '[]',
    result_json  TEXT DEFAULT '{}',
    started_at   REAL DEFAULT 0,
    finished_at  REAL DEFAULT 0,
    updated_at   REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS assets (
    id         TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,     -- image | driver | tool
    name       TEXT NOT NULL,
    path       TEXT DEFAULT '',
    meta       TEXT DEFAULT '{}',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS gpu_credentials (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,        -- 凭据别名
    host         TEXT NOT NULL,
    port         INTEGER DEFAULT 22,
    username     TEXT DEFAULT 'root',
    password_enc TEXT DEFAULT '',
    os_family    TEXT DEFAULT '',       -- 探测到的系统家族（可选）
    created_at   TEXT,
    updated_at   TEXT
);
CREATE TABLE IF NOT EXISTS pxe_leases (
    mac        TEXT PRIMARY KEY,        -- 小写冒号分隔 MAC
    ip         TEXT DEFAULT '',
    hostname   TEXT DEFAULT '',
    arch       TEXT DEFAULT '',         -- bios / efi64 / efi32 / efiarm64
    is_static  INTEGER DEFAULT 0,       -- 1 = MAC 静态绑定，不随租约过期回收
    expires    INTEGER DEFAULT 0,       -- Unix 时间戳；0 表示不过期
    seen_at    TEXT
);
CREATE TABLE IF NOT EXISTS pxe_isos (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    filename       TEXT UNIQUE NOT NULL,   -- 相对于 ISO 目录的文件名
    display_name   TEXT DEFAULT '',
    os_family      TEXT NOT NULL,          -- ubuntu / centos / windows / debian ...
    os_variant     TEXT DEFAULT '',        -- server / desktop / minimal
    version        TEXT DEFAULT '',
    arch           TEXT DEFAULT 'amd64',
    size_bytes     INTEGER DEFAULT 0,
    sha256         TEXT DEFAULT '',
    source         TEXT DEFAULT 'import',  -- upload / copy-local / import
    boot_strategy  TEXT DEFAULT '',        -- eiso / wimboot / full-iso / esxi
    status         TEXT DEFAULT 'pending', -- pending / ready / error
    error_msg      TEXT DEFAULT '',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pxe_menu_templates (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    name                 TEXT UNIQUE NOT NULL,
    description          TEXT DEFAULT '',
    is_default           INTEGER DEFAULT 0,
    entries_json         TEXT NOT NULL,     -- [{iso_id,label,kernel_args,order,group,enabled}]
    global_settings_json TEXT DEFAULT '{}', -- {menu-timeout,default-target,title}
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pxe_clients (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    mac                  TEXT UNIQUE NOT NULL,
    hostname             TEXT DEFAULT '',
    ip_address           TEXT DEFAULT '',
    group_name           TEXT DEFAULT 'default',
    assigned_iso_id      INTEGER,           -- 绑定 ISO，覆盖菜单选择
    assigned_template_id INTEGER,           -- 绑定菜单模板
    arch                 TEXT DEFAULT '',
    boot_count           INTEGER DEFAULT 0,
    last_boot_at         TEXT DEFAULT '',
    install_status       TEXT DEFAULT 'unknown',  -- unknown/installing/installed/failed
    notes                TEXT DEFAULT '',
    first_seen_at        TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pxe_machines (
    serial_number   TEXT PRIMARY KEY,       -- DMI product_serial，anaconda 带 X-System-Serial-Number 上来
    device_label    TEXT UNIQUE,            -- 设备标签（机房/机柜位）
    hostname        TEXT UNIQUE,            -- 最终系统 hostname
    bmc_id          TEXT DEFAULT '',        -- 关联 bmcs.id（可空，后可补）
    ipmi_ip         TEXT DEFAULT '',
    ipmi_mask       TEXT DEFAULT '',
    ipmi_gw         TEXT DEFAULT '',
    mg_ip           TEXT DEFAULT '',        -- 业务/管理网 IP
    mg_mask         TEXT DEFAULT '',
    mg_gw           TEXT DEFAULT '',
    dns             TEXT DEFAULT '',
    mg_nic_mac      TEXT DEFAULT '',        -- 业务网卡 MAC：应答文件里按 MAC 选网卡
    model           TEXT DEFAULT '',        -- 机型（可由 BMC inventory 回填）
    os_id           TEXT DEFAULT '',        -- pxe_isos.id 或 catalog distro
    raid_spec_json  TEXT DEFAULT '',        -- {level,drives,controller_id,tool,volume_name,...}
    network_json    TEXT DEFAULT '',        -- per-machine 覆盖：{dhcp,ip,mask,gw,dns[],nic_mac,nic_name}
    install_status  TEXT DEFAULT 'pending', -- pending/raid_ok/booting/installing/installed/failed
    stage           TEXT DEFAULT '',        -- 当前阶段说明（看板用）
    last_error      TEXT DEFAULT '',
    ks_request_count INTEGER DEFAULT 0,     -- anaconda 请求过几次应答文件
    nics_json         TEXT DEFAULT '',      -- anaconda 上报的全部网卡 [{name,mac}]（CMDB 用）
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pxe_install_plans (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT UNIQUE NOT NULL,   -- 方案名，如「Ubuntu 24.04 静态 IP + 自定义分区」
    os_type             TEXT NOT NULL,          -- 适用系统：ubuntu/centos/kylin/openeuler/esxi/windows...
    version             TEXT DEFAULT '',        -- 空 = 该 OS 全部版本
    is_default          INTEGER DEFAULT 0,
    enabled             INTEGER DEFAULT 1,
    partition_plan_json TEXT DEFAULT '',        -- 结构化分区表（见 xibmc/partition.py）
    admin_password_enc  TEXT DEFAULT '',        -- crypto 加密；空 = 用全局默认 root 密码
    username            TEXT DEFAULT '',        -- 除 root 外额外创建的普通用户
    timezone            TEXT DEFAULT 'Asia/Shanghai',
    dns                 TEXT DEFAULT '',
    network_json        TEXT DEFAULT '',        -- {dhcp:bool, ip, mask, gateway, dns}
    raid_spec_json      TEXT DEFAULT '',        -- {level,drives[],hotspare,tool,write_cache}
    script_os_id        TEXT DEFAULT '',        -- 预览/写入安装脚本时用的目标镜像
    extra_params_json   TEXT DEFAULT '',
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS log_pull_jobs (
    id             TEXT PRIMARY KEY,
    name           TEXT DEFAULT '',           -- 任务别名（缺省用 hostname/host）
    host           TEXT NOT NULL,             -- 目标 IP / 主机名
    port           INTEGER DEFAULT 22,
    os_family      TEXT DEFAULT 'auto',       -- linux | windows | auto（探测后回写）
    username       TEXT DEFAULT '',
    password_enc   TEXT DEFAULT '',           -- crypto 加密，出参脱敏
    transport      TEXT DEFAULT 'auto',       -- auto | ssh | winrm | push
    transport_used TEXT DEFAULT '',           -- 实际生效通道
    record_id      TEXT DEFAULT '',           -- 关联操作系统采集记录
    sources_json   TEXT DEFAULT '[]',         -- 采集的日志源 key 列表
    limits_json    TEXT DEFAULT '{}',         -- {max_bytes, max_files}
    status         TEXT DEFAULT 'pending',    -- pending/running/ok/failed
    message        TEXT DEFAULT '',
    files_json     TEXT DEFAULT '[]',         -- [{path,size,source,mtime}]
    total_bytes    INTEGER DEFAULT 0,
    file_count     INTEGER DEFAULT 0,
    archive        TEXT DEFAULT '',           -- zip 绝对路径
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    finished_at    TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS support_cases (
    id            TEXT PRIMARY KEY,
    log_text      TEXT NOT NULL,            -- 日志（原始报错/日志片段）
    machine_model TEXT DEFAULT '',          -- 机型（如 Lenovo ThinkSystem SR650 V3）
    os_version    TEXT DEFAULT '',          -- 系统版本（如 Ubuntu 24.04 / Windows Server 2022）
    fault_cause   TEXT NOT NULL,            -- 故障原因
    resolution    TEXT NOT NULL,            -- 解决办法
    attachments   TEXT DEFAULT '[]',        -- 附件元数据 JSON
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS implementation_records (
    id                  TEXT PRIMARY KEY,
    project_name        TEXT DEFAULT '',
    customer_name       TEXT DEFAULT '',
    device_model        TEXT DEFAULT '',
    serial_number       TEXT DEFAULT '',
    os_version          TEXT DEFAULT '',
    implementation_type TEXT DEFAULT '',
    status              TEXT DEFAULT '',
    owner               TEXT DEFAULT '',
    implemented_at      TEXT DEFAULT '',
    notes               TEXT DEFAULT '',
    attachments         TEXT DEFAULT '{}',
    hardware_json       TEXT DEFAULT '{}',
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);
"""

_BMC_PUBLIC_COLS = "id, name, host, vendor, username, port, tags, created_at, last_seen"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def _db():
    """连接上下文：退出时提交（或回滚）并关闭，避免长生命周期进程句柄泄漏。"""
    conn = _conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with _db() as conn:
        conn.executescript(_SCHEMA)
        # 兼容旧库：补齐 tasks.result 列
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        if "result" not in cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN result TEXT DEFAULT ''")
        # 兼容旧库：补齐 pxe_machines.nics_json 列（anaconda 上报的网卡清单）
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(pxe_machines)").fetchall()}
        if "nics_json" not in cols:
            conn.execute("ALTER TABLE pxe_machines ADD COLUMN nics_json TEXT DEFAULT ''")
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(support_cases)").fetchall()}
        if "attachments" not in cols:
            conn.execute("ALTER TABLE support_cases ADD COLUMN attachments TEXT DEFAULT '[]'")
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(implementation_records)").fetchall()}
        if "hardware_json" not in cols:
            conn.execute("ALTER TABLE implementation_records ADD COLUMN hardware_json TEXT DEFAULT '{}'")
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(log_pull_jobs)").fetchall()}
        if "record_id" not in cols:
            conn.execute("ALTER TABLE log_pull_jobs ADD COLUMN record_id TEXT DEFAULT ''")


def save_stress_run(run: dict[str, Any]) -> None:
    now = time.time()
    with _db() as conn:
        conn.execute(
            """INSERT INTO stress_runs
            (id, host_id, hostname, status, params_json, payload_json, logs_json,
             metrics_json, result_json, started_at, finished_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
              host_id=excluded.host_id, hostname=excluded.hostname, status=excluded.status,
              params_json=excluded.params_json, payload_json=excluded.payload_json,
              logs_json=excluded.logs_json, metrics_json=excluded.metrics_json,
              result_json=excluded.result_json, started_at=excluded.started_at,
              finished_at=excluded.finished_at, updated_at=excluded.updated_at""",
            (
                run["id"], run.get("host_id", ""), run.get("hostname", ""), run.get("status", "pending"),
                json.dumps(run.get("params", {}), ensure_ascii=False),
                json.dumps(run.get("payload", {}), ensure_ascii=False),
                json.dumps(run.get("logs", []), ensure_ascii=False),
                json.dumps(run.get("metrics", []), ensure_ascii=False),
                json.dumps(run.get("result", {}), ensure_ascii=False),
                float(run.get("started_at") or 0), float(run.get("finished_at") or 0), now,
            ),
        )


def list_stress_runs(limit: int = 100) -> list[dict[str, Any]]:
    with _db() as conn:
        rows = conn.execute("SELECT * FROM stress_runs ORDER BY updated_at DESC LIMIT ?", (int(limit),)).fetchall()
    return [_stress_run_row(row) for row in rows]


def get_stress_run(run_id: str) -> dict[str, Any] | None:
    with _db() as conn:
        row = conn.execute("SELECT * FROM stress_runs WHERE id=?", (run_id,)).fetchone()
    return _stress_run_row(row) if row else None


def _stress_run_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"], "host_id": row["host_id"], "hostname": row["hostname"],
        "status": row["status"], "params": json.loads(row["params_json"] or "{}"),
        "payload": json.loads(row["payload_json"] or "{}"), "logs": json.loads(row["logs_json"] or "[]"),
        "metrics": json.loads(row["metrics_json"] or "[]"), "result": json.loads(row["result_json"] or "{}"),
        "started_at": row["started_at"], "finished_at": row["finished_at"],
    }


# ----------------------------- BMC -----------------------------

def _to_bmc(row: sqlite3.Row, with_secret: bool = False) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "name": row["name"],
        "host": row["host"],
        "vendor": row["vendor"],
        "username": row["username"],
        "port": row["port"],
        "tags": json.loads(row["tags"] or "[]"),
        "created_at": row["created_at"],
        "last_seen": row["last_seen"],
    }
    if with_secret:
        data["password"] = crypto.decrypt(row["password_enc"] or "")
    return data


def list_bmcs() -> list[dict[str, Any]]:
    with _db() as conn:
        rows = conn.execute(f"SELECT {_BMC_PUBLIC_COLS} FROM bmcs ORDER BY created_at DESC").fetchall()
    return [_to_bmc(r, with_secret=False) for r in rows]


def get_bmc(bmc_id: str) -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute("SELECT * FROM bmcs WHERE id = ?", (bmc_id,)).fetchone()
    return _to_bmc(row, with_secret=True) if row else None


def add_bmc(data: dict[str, Any]) -> dict[str, Any]:
    host = data["host"]
    with _db() as conn:
        existing = conn.execute(
            "SELECT id FROM bmcs WHERE host = ? COLLATE NOCASE", (host,)
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE bmcs SET name=?, vendor=?, username=?, port=?, tags=?, "
                "password_enc=CASE WHEN ? <> '' THEN ? ELSE password_enc END "
                "WHERE id=?",
                (
                    data["name"],
                    data.get("vendor", "mock"),
                    data.get("username", ""),
                    data.get("port"),
                    json.dumps(data.get("tags", []), ensure_ascii=False),
                    crypto.encrypt(data.get("password", "")),
                    crypto.encrypt(data.get("password", "")),
                    existing["id"],
                ),
            )
            bmc_id = existing["id"]
        else:
            bmc_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO bmcs(id, name, host, vendor, username, password_enc, port, tags, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    bmc_id,
                    data["name"],
                    host,
                    data.get("vendor", "mock"),
                    data.get("username", ""),
                    crypto.encrypt(data.get("password", "")),
                    data.get("port"),
                    json.dumps(data.get("tags", []), ensure_ascii=False),
                    _now(),
                ),
            )
    result = get_bmc(bmc_id)
    assert result is not None
    result.pop("password", None)
    return result


def delete_bmc(bmc_id: str) -> bool:
    with _db() as conn:
        cur = conn.execute("DELETE FROM bmcs WHERE id = ?", (bmc_id,))
    return cur.rowcount > 0


def touch_bmc(bmc_id: str) -> None:
    with _db() as conn:
        conn.execute("UPDATE bmcs SET last_seen = ? WHERE id = ?", (_now(), bmc_id))


# 允许就地更新的字段（host/id 不可改，避免记录错位）
_MUTABLE_BMC_FIELDS = ("name", "vendor", "username", "port", "tags")


def update_bmc(bmc_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    """就地更新 BMC 记录的指定字段；返回更新后的记录，不存在返回 None。

    支持 vendor / username / port / name / tags，以及 password（加密存储）。
    password 缺省或为 None 表示不改动，避免误清空已保存凭据。
    """
    sets: list[str] = []
    params: list[Any] = []

    for field in _MUTABLE_BMC_FIELDS:
        if field not in data:
            continue
        value = data[field]
        if field == "tags":
            value = json.dumps(value or [], ensure_ascii=False)
        sets.append(f"{field} = ?")
        params.append(value)

    if "password" in data and data["password"] is not None:
        sets.append("password_enc = ?")
        params.append(crypto.encrypt(str(data["password"])))

    if not sets:
        return get_bmc(bmc_id)

    params.append(bmc_id)
    with _db() as conn:
        cur = conn.execute(
            f"UPDATE bmcs SET {', '.join(sets)} WHERE id = ?", params
        )
        if cur.rowcount == 0:
            return None
    return get_bmc(bmc_id)


def find_bmc_by_host(host: str) -> Optional[dict[str, Any]]:
    """按带外地址查找已入库的 BMC（用于扫描去重与厂商修正）。"""
    with _db() as conn:
        row = conn.execute("SELECT id FROM bmcs WHERE host = ?", (host,)).fetchone()
    return get_bmc(row["id"]) if row else None


# ----------------------------- Task -----------------------------

def _to_task(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "status": row["status"],
        "targets": json.loads(row["targets"] or "[]"),
        "params": json.loads(row["params"] or "{}"),
        "message": row["message"] or "",
        "result": json.loads(row["result"]) if (row["result"] or "").strip() else None,
        "progress": row["progress"] or 0,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def add_task(kind: str, targets: list[str], params: dict[str, Any]) -> dict[str, Any]:
    task_id = str(uuid.uuid4())
    now = _now()
    with _db() as conn:
        conn.execute(
            "INSERT INTO tasks(id, kind, status, targets, params, message, progress, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (task_id, kind, "pending", json.dumps(targets, ensure_ascii=False),
             json.dumps(params, ensure_ascii=False, default=str), "", 0, now, now),
        )
    task = get_task(task_id)
    assert task is not None
    return task


def update_task(task_id: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = _now()
    if "result" in fields and not isinstance(fields["result"], str):
        fields["result"] = json.dumps(fields["result"], ensure_ascii=False, default=str)
    cols = ", ".join(f"{k} = ?" for k in fields)
    with _db() as conn:
        conn.execute(f"UPDATE tasks SET {cols} WHERE id = ?", (*fields.values(), task_id))


def get_task(task_id: str) -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return _to_task(row) if row else None


def delete_task(task_id: str) -> bool:
    """删除单个任务。"""
    with _db() as conn:
        cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    return cur.rowcount > 0


def delete_tasks(task_ids: list[str]) -> int:
    """批量删除任务，返回删除行数。"""
    if not task_ids:
        return 0
    placeholders = ",".join("?" for _ in task_ids)
    with _db() as conn:
        cur = conn.execute(f"DELETE FROM tasks WHERE id IN ({placeholders})", tuple(task_ids))
    return cur.rowcount


def list_tasks(limit: int = 100, kind: str | None = None) -> list[dict[str, Any]]:
    with _db() as conn:
        if kind:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE kind = ? ORDER BY created_at DESC LIMIT ?", (kind, limit)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
    return [_to_task(r) for r in rows]


# ----------------------------- Asset（镜像/驱动/工具库） -----------------------------

def _to_asset(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "name": row["name"],
        "path": row["path"] or "",
        "meta": json.loads(row["meta"] or "{}"),
        "created_at": row["created_at"],
    }


def list_assets(kind: str | None = None) -> list[dict[str, Any]]:
    with _db() as conn:
        if kind:
            rows = conn.execute(
                "SELECT * FROM assets WHERE kind = ? ORDER BY created_at DESC", (kind,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM assets ORDER BY created_at DESC").fetchall()
    return [_to_asset(r) for r in rows]


def get_asset(asset_id: str) -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    return _to_asset(row) if row else None


def add_asset(kind: str, name: str, path: str = "", meta: dict[str, Any] | None = None) -> dict[str, Any]:
    asset_id = str(uuid.uuid4())
    with _db() as conn:
        conn.execute(
            "INSERT INTO assets(id, kind, name, path, meta, created_at) VALUES (?,?,?,?,?,?)",
            (asset_id, kind, name, path, json.dumps(meta or {}, ensure_ascii=False), _now()),
        )
    result = get_asset(asset_id)
    assert result is not None
    return result


def delete_asset(asset_id: str) -> bool:
    with _db() as conn:
        cur = conn.execute("DELETE FROM assets WHERE id = ?", (asset_id,))
    return cur.rowcount > 0


# ----------------------------- 系统配置（key-value） -----------------------------

def get_setting(key: str, default: str = "") -> str:
    with _db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with _db() as conn:
        conn.execute(
            "INSERT INTO settings(key, value, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, value, _now()),
        )


def list_settings() -> dict[str, str]:
    with _db() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {r["key"]: r["value"] for r in rows}


# ----------------------------- 本机 PXE 租约 -----------------------------

def _to_pxe_lease(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "mac": row["mac"],
        "ip": row["ip"] or "",
        "hostname": row["hostname"] or "",
        "arch": row["arch"] or "",
        "static": bool(row["is_static"]),
        "expires": int(row["expires"] or 0),
        "seen_at": row["seen_at"] or "",
    }


def list_pxe_leases() -> list[dict[str, Any]]:
    """列出本机 PXE 服务记录的全部租约（含 MAC 静态绑定）。"""
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM pxe_leases ORDER BY is_static DESC, seen_at DESC"
        ).fetchall()
    return [_to_pxe_lease(r) for r in rows]


def replace_pxe_leases(leases: list[dict[str, Any]]) -> None:
    """用当前内存快照整表覆盖租约。

    静态绑定（is_static=1）由本函数一并保留：调用方传入的快照已含 static 标记。
    """
    with _db() as conn:
        conn.execute("DELETE FROM pxe_leases")
        for item in leases or []:
            mac = str(item.get("mac") or "").lower()
            if not mac:
                continue
            conn.execute(
                "INSERT INTO pxe_leases(mac, ip, hostname, arch, is_static, expires, seen_at) "
                "VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(mac) DO UPDATE SET ip=excluded.ip, hostname=excluded.hostname, "
                "arch=excluded.arch, is_static=excluded.is_static, expires=excluded.expires, "
                "seen_at=excluded.seen_at",
                (
                    mac,
                    str(item.get("ip") or ""),
                    str(item.get("hostname") or ""),
                    str(item.get("arch") or ""),
                    1 if item.get("static") else 0,
                    int(item.get("expires") or 0),
                    _now(),
                ),
            )


def get_pxe_static_bindings() -> dict[str, str]:
    """返回 MAC → IP 的静态绑定表。"""
    with _db() as conn:
        rows = conn.execute(
            "SELECT mac, ip FROM pxe_leases WHERE is_static = 1"
        ).fetchall()
    return {r["mac"]: r["ip"] for r in rows if r["ip"]}


def upsert_pxe_static_binding(mac: str, ip: str, hostname: str = "") -> bool:
    """新增或更新一条 MAC 静态绑定；ip 传空表示删除该绑定。"""
    mac = str(mac or "").strip().lower()
    ip = str(ip or "").strip()
    if not mac:
        return False
    with _db() as conn:
        if not ip:
            conn.execute("DELETE FROM pxe_leases WHERE mac = ?", (mac,))
            return True
        conn.execute(
            "INSERT INTO pxe_leases(mac, ip, hostname, arch, is_static, expires, seen_at) "
            "VALUES (?,?,?,'',1,0,?) "
            "ON CONFLICT(mac) DO UPDATE SET ip=excluded.ip, hostname=excluded.hostname, "
            "is_static=1, expires=0, seen_at=excluded.seen_at",
            (mac, ip, str(hostname or ""), _now()),
        )
    return True


# ----------------------------- GPU SSH 凭据 -----------------------------

_GPU_CRED_PUBLIC_COLS = "id, name, host, port, username, os_family, created_at, updated_at"


def _to_gpu_cred(row: sqlite3.Row, with_secret: bool = False) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "name": row["name"],
        "host": row["host"],
        "port": row["port"],
        "username": row["username"],
        "os_family": row["os_family"] or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if with_secret:
        data["password"] = crypto.decrypt(row["password_enc"] or "")
    return data


def list_gpu_credentials() -> list[dict[str, Any]]:
    with _db() as conn:
        rows = conn.execute(
            f"SELECT {_GPU_CRED_PUBLIC_COLS} FROM gpu_credentials ORDER BY updated_at DESC"
        ).fetchall()
    return [_to_gpu_cred(r, with_secret=False) for r in rows]


def get_gpu_credential(cred_id: str) -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute("SELECT * FROM gpu_credentials WHERE id = ?", (cred_id,)).fetchone()
    return _to_gpu_cred(row, with_secret=True) if row else None


def add_gpu_credential(data: dict[str, Any]) -> dict[str, Any]:
    cred_id = str(uuid.uuid4())
    now = _now()
    with _db() as conn:
        conn.execute(
            "INSERT INTO gpu_credentials(id, name, host, port, username, password_enc, os_family, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                cred_id,
                data["name"],
                data["host"],
                data.get("port", 22),
                data.get("username", "root"),
                crypto.encrypt(data.get("password", "")),
                data.get("os_family", ""),
                now,
                now,
            ),
        )
    result = get_gpu_credential(cred_id)
    assert result is not None
    result.pop("password", None)
    return result


def update_gpu_credential(cred_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    fields: dict[str, Any] = {"updated_at": _now()}
    if "name" in data:
        fields["name"] = data["name"]
    if "host" in data:
        fields["host"] = data["host"]
    if "port" in data:
        fields["port"] = data["port"]
    if "username" in data:
        fields["username"] = data["username"]
    if "password" in data:
        fields["password_enc"] = crypto.encrypt(data["password"])
    if "os_family" in data:
        fields["os_family"] = data["os_family"]
    cols = ", ".join(f"{k} = ?" for k in fields)
    with _db() as conn:
        conn.execute(f"UPDATE gpu_credentials SET {cols} WHERE id = ?", (*fields.values(), cred_id))
    return get_gpu_credential(cred_id)


def delete_gpu_credential(cred_id: str) -> bool:
    with _db() as conn:
        cur = conn.execute("DELETE FROM gpu_credentials WHERE id = ?", (cred_id,))
    return cur.rowcount > 0


# ----------------------------- PXE ISO 目录 -----------------------------

def list_pxe_isos() -> list[dict[str, Any]]:
    with _db() as conn:
        rows = conn.execute("SELECT * FROM pxe_isos ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


def get_pxe_iso(iso_id: int) -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute("SELECT * FROM pxe_isos WHERE id = ?", (iso_id,)).fetchone()
    return dict(row) if row else None


def get_pxe_iso_by_filename(filename: str) -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute("SELECT * FROM pxe_isos WHERE filename = ?", (filename,)).fetchone()
    return dict(row) if row else None


def insert_pxe_iso(data: dict[str, Any]) -> int:
    now = _now()
    with _db() as conn:
        cur = conn.execute(
            "INSERT INTO pxe_isos(filename, display_name, os_family, os_variant, version, arch, "
            "size_bytes, sha256, source, boot_strategy, status, error_msg, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                data["filename"],
                data.get("display_name", ""),
                data["os_family"],
                data.get("os_variant", ""),
                data.get("version", ""),
                data.get("arch", "amd64"),
                int(data.get("size_bytes") or 0),
                data.get("sha256", ""),
                data.get("source", "import"),
                data.get("boot_strategy", ""),
                data.get("status", "pending"),
                data.get("error_msg", ""),
                now,
                now,
            ),
        )
    return int(cur.lastrowid or 0)


def update_pxe_iso(iso_id: int, data: dict[str, Any]) -> bool:
    if not data:
        return False
    fields = dict(data)
    fields["updated_at"] = _now()
    cols = ", ".join(f"{k} = ?" for k in fields)
    with _db() as conn:
        cur = conn.execute(f"UPDATE pxe_isos SET {cols} WHERE id = ?", (*fields.values(), iso_id))
    return cur.rowcount > 0


def delete_pxe_iso(iso_id: int) -> bool:
    with _db() as conn:
        cur = conn.execute("DELETE FROM pxe_isos WHERE id = ?", (iso_id,))
    return cur.rowcount > 0


# ----------------------------- PXE 菜单模板 -----------------------------

def list_pxe_menu_templates() -> list[dict[str, Any]]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM pxe_menu_templates ORDER BY is_default DESC, updated_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_pxe_menu_template(tpl_id: int) -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute("SELECT * FROM pxe_menu_templates WHERE id = ?", (tpl_id,)).fetchone()
    return dict(row) if row else None


def get_default_pxe_menu_template() -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM pxe_menu_templates WHERE is_default = 1 ORDER BY updated_at DESC"
        ).fetchone()
    return dict(row) if row else None


def insert_pxe_menu_template(data: dict[str, Any]) -> int:
    now = _now()
    with _db() as conn:
        if data.get("is_default"):
            conn.execute("UPDATE pxe_menu_templates SET is_default = 0")
        cur = conn.execute(
            "INSERT INTO pxe_menu_templates(name, description, is_default, entries_json, "
            "global_settings_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            (
                data["name"],
                data.get("description", ""),
                1 if data.get("is_default") else 0,
                data["entries_json"],
                data.get("global_settings_json", "{}"),
                now,
                now,
            ),
        )
    return int(cur.lastrowid or 0)


def update_pxe_menu_template(tpl_id: int, data: dict[str, Any]) -> bool:
    if not data:
        return False
    fields = dict(data)
    fields["updated_at"] = _now()
    with _db() as conn:
        if fields.get("is_default"):
            conn.execute("UPDATE pxe_menu_templates SET is_default = 0 WHERE id != ?", (tpl_id,))
        cols = ", ".join(f"{k} = ?" for k in fields)
        cur = conn.execute(
            f"UPDATE pxe_menu_templates SET {cols} WHERE id = ?", (*fields.values(), tpl_id)
        )
    return cur.rowcount > 0


def delete_pxe_menu_template(tpl_id: int) -> bool:
    with _db() as conn:
        cur = conn.execute("DELETE FROM pxe_menu_templates WHERE id = ?", (tpl_id,))
    return cur.rowcount > 0


# ----------------------------- 装机方案 -----------------------------

def list_pxe_install_plans(os_type: str = "") -> list[dict[str, Any]]:
    """装机方案列表；传 os_type 时只返回该系统（含 version 为空的通用方案）。"""
    sql = "SELECT * FROM pxe_install_plans"
    args: tuple[Any, ...] = ()
    if os_type:
        sql += " WHERE os_type = ?"
        args = (os_type,)
    sql += " ORDER BY is_default DESC, os_type, version, updated_at DESC"
    with _db() as conn:
        rows = conn.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def get_pxe_install_plan(plan_id: int) -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM pxe_install_plans WHERE id = ?", (plan_id,)
        ).fetchone()
    return dict(row) if row else None


def get_default_pxe_install_plan() -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM pxe_install_plans WHERE is_default = 1 ORDER BY updated_at DESC"
        ).fetchone()
    return dict(row) if row else None


def insert_pxe_install_plan(data: dict[str, Any]) -> int:
    now = _now()
    with _db() as conn:
        if data.get("is_default"):
            conn.execute("UPDATE pxe_install_plans SET is_default = 0")
        cur = conn.execute(
            "INSERT INTO pxe_install_plans(name, os_type, version, is_default, enabled, "
            "partition_plan_json, admin_password_enc, username, timezone, dns, network_json, "
            "raid_spec_json, script_os_id, extra_params_json, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                data["name"],
                data.get("os_type", ""),
                data.get("version", ""),
                1 if data.get("is_default") else 0,
                1 if data.get("enabled", True) else 0,
                data.get("partition_plan_json", ""),
                data.get("admin_password_enc", ""),
                data.get("username", ""),
                data.get("timezone", "Asia/Shanghai"),
                data.get("dns", ""),
                data.get("network_json", ""),
                data.get("raid_spec_json", ""),
                data.get("script_os_id", ""),
                data.get("extra_params_json", ""),
                now,
                now,
            ),
        )
    return int(cur.lastrowid or 0)


def update_pxe_install_plan(plan_id: int, data: dict[str, Any]) -> bool:
    if not data:
        return False
    fields = dict(data)
    fields["updated_at"] = _now()
    with _db() as conn:
        if fields.get("is_default"):
            conn.execute("UPDATE pxe_install_plans SET is_default = 0 WHERE id != ?", (plan_id,))
        cols = ", ".join(f"{k} = ?" for k in fields)
        cur = conn.execute(
            f"UPDATE pxe_install_plans SET {cols} WHERE id = ?", (*fields.values(), plan_id)
        )
    return cur.rowcount > 0


def delete_pxe_install_plan(plan_id: int) -> bool:
    with _db() as conn:
        cur = conn.execute("DELETE FROM pxe_install_plans WHERE id = ?", (plan_id,))
    return cur.rowcount > 0


def set_default_pxe_install_plan(plan_id: int) -> bool:
    with _db() as conn:
        conn.execute("UPDATE pxe_install_plans SET is_default = 0")
        cur = conn.execute(
            "UPDATE pxe_install_plans SET is_default = 1, updated_at = ? WHERE id = ?",
            (_now(), plan_id),
        )
    return cur.rowcount > 0


# ----------------------------- PXE 客户端注册表 -----------------------------

def list_pxe_clients(group: str = "") -> list[dict[str, Any]]:
    sql = "SELECT * FROM pxe_clients"
    args: tuple[Any, ...] = ()
    if group:
        sql += " WHERE group_name = ?"
        args = (group,)
    sql += " ORDER BY updated_at DESC"
    with _db() as conn:
        rows = conn.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def get_pxe_client_by_mac(mac: str) -> Optional[dict[str, Any]]:
    mac = str(mac or "").strip().lower()
    if not mac:
        return None
    with _db() as conn:
        row = conn.execute("SELECT * FROM pxe_clients WHERE mac = ?", (mac,)).fetchone()
    return dict(row) if row else None


def upsert_pxe_client(mac: str, data: dict[str, Any]) -> int:
    """插入或更新客户端；首次出现时创建，之后按传入字段局部更新。"""
    mac = str(mac or "").strip().lower()
    if not mac:
        return 0
    existing = get_pxe_client_by_mac(mac)
    now = _now()
    with _db() as conn:
        if existing is None:
            cur = conn.execute(
                "INSERT INTO pxe_clients(mac, hostname, ip_address, group_name, assigned_iso_id, "
                "assigned_template_id, arch, boot_count, last_boot_at, install_status, notes, "
                "first_seen_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    mac,
                    data.get("hostname", ""),
                    data.get("ip_address", ""),
                    data.get("group_name", "default"),
                    data.get("assigned_iso_id"),
                    data.get("assigned_template_id"),
                    data.get("arch", ""),
                    int(data.get("boot_count") or 0),
                    data.get("last_boot_at", ""),
                    data.get("install_status", "unknown"),
                    data.get("notes", ""),
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid or 0)
        fields = {k: v for k, v in data.items() if k in (
            "hostname", "ip_address", "group_name", "assigned_iso_id", "assigned_template_id",
            "arch", "boot_count", "last_boot_at", "install_status", "notes",
        )}
        if not fields:
            return int(existing["id"])
        fields["updated_at"] = now
        cols = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE pxe_clients SET {cols} WHERE mac = ?", (*fields.values(), mac))
    return int(existing["id"])


def delete_pxe_client(mac: str) -> bool:
    with _db() as conn:
        cur = conn.execute("DELETE FROM pxe_clients WHERE mac = ?", (str(mac).lower(),))
    return cur.rowcount > 0


def delete_pxe_clients(macs: list[str]) -> int:
    """批量删除客户端记录，返回实际删除的行数（供清理历史记录用）。"""
    targets = [str(m or "").strip().lower() for m in (macs or []) if str(m or "").strip()]
    if not targets:
        return 0
    with _db() as conn:
        cur = conn.executemany("DELETE FROM pxe_clients WHERE mac = ?",
                               [(m,) for m in targets])
    return int(cur.rowcount or 0)


# ----------------------------- PXE 物理机档案 -----------------------------
# 批量装机的"花名册"：序列号是 anaconda 请求应答文件时的唯一寻址键。

_MACHINE_COLS = (
    "serial_number", "device_label", "hostname", "bmc_id",
    "ipmi_ip", "ipmi_mask", "ipmi_gw",
    "mg_ip", "mg_mask", "mg_gw", "dns", "mg_nic_mac", "model", "os_id",
    "raid_spec_json", "network_json", "install_status", "stage", "last_error",
    "ks_request_count", "nics_json",
)


def list_pxe_machines(status: str = "", group: str = "") -> list[dict[str, Any]]:
    """机器档案列表；status 过滤装机状态。按设备标签排序，便于与 Excel 对照。"""
    sql = "SELECT * FROM pxe_machines"
    args: tuple[Any, ...] = ()
    where: list[str] = []
    if status:
        where.append("install_status = ?")
        args += (status,)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY device_label, serial_number"
    with _db() as conn:
        rows = conn.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def get_pxe_machine(serial: str) -> Optional[dict[str, Any]]:
    serial = str(serial or "").strip()
    if not serial:
        return None
    with _db() as conn:
        row = conn.execute("SELECT * FROM pxe_machines WHERE serial_number = ?",
                           (serial,)).fetchone()
    return dict(row) if row else None


def upsert_pxe_machine(serial: str, data: dict[str, Any]) -> str:
    """插入或局部更新机器档案；首次出现时创建，之后只改传入的字段。"""
    serial = str(serial or "").strip()
    if not serial:
        raise ValueError("serial_number 不能为空")
    now = _now()
    fields = {k: v for k, v in (data or {}).items() if k in _MACHINE_COLS}
    with _db() as conn:
        existing = conn.execute("SELECT serial_number FROM pxe_machines WHERE serial_number = ?",
                                (serial,)).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO pxe_machines(serial_number, device_label, hostname, bmc_id, "
                "ipmi_ip, ipmi_mask, ipmi_gw, mg_ip, mg_mask, mg_gw, dns, mg_nic_mac, model, "
                "os_id, raid_spec_json, network_json, nics_json, install_status, stage, "
                "last_error, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    serial,
                    str(data.get("device_label") or ""),
                    # hostname 有 UNIQUE 约束：留空会让第二台空 hostname 的机器
                    # 直接撞唯一键，默认用序列号顶上（与 device_label 同一策略）
                    str(data.get("hostname") or serial),
                    str(data.get("bmc_id") or ""),
                    str(data.get("ipmi_ip") or ""),
                    str(data.get("ipmi_mask") or ""),
                    str(data.get("ipmi_gw") or ""),
                    str(data.get("mg_ip") or ""),
                    str(data.get("mg_mask") or ""),
                    str(data.get("mg_gw") or ""),
                    str(data.get("dns") or ""),
                    str(data.get("mg_nic_mac") or "").lower(),
                    str(data.get("model") or ""),
                    str(data.get("os_id") or ""),
                    _dumps(data.get("raid_spec_json")),
                    _dumps(data.get("network_json")),
                    _dumps(data.get("nics_json")),
                    str(data.get("install_status") or "pending"),
                    str(data.get("stage") or ""),
                    str(data.get("last_error") or ""),
                    now,
                    now,
                ),
            )
            return serial
        if not fields:
            return serial
        fields["updated_at"] = now
        if "mg_nic_mac" in fields:
            fields["mg_nic_mac"] = str(fields["mg_nic_mac"] or "").lower()
        if "raid_spec_json" in fields:
            fields["raid_spec_json"] = _dumps(fields["raid_spec_json"])
        if "network_json" in fields:
            fields["network_json"] = _dumps(fields["network_json"])
        cols = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE pxe_machines SET {cols} WHERE serial_number = ?",
                     (*fields.values(), serial))
    return serial


def delete_pxe_machine(serial: str) -> bool:
    with _db() as conn:
        cur = conn.execute("DELETE FROM pxe_machines WHERE serial_number = ?",
                           (str(serial or "").strip(),))
    return cur.rowcount > 0


def count_pxe_machines_by_status() -> dict[str, int]:
    """按装机状态分组计数（看板用）。"""
    with _db() as conn:
        rows = conn.execute(
            "SELECT install_status, COUNT(*) AS n FROM pxe_machines "
            "GROUP BY install_status").fetchall()
    return {r["install_status"]: int(r["n"]) for r in rows}


# ----------------------------- 远端日志拉取任务 -----------------------------

def _to_log_pull_job(row: sqlite3.Row, with_secret: bool = False) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "name": row["name"],
        "host": row["host"],
        "port": row["port"],
        "os_family": row["os_family"],
        "username": row["username"],
        "transport": row["transport"],
        "transport_used": row["transport_used"],
        "record_id": row["record_id"],
        "sources": json.loads(row["sources_json"] or "[]"),
        "limits": json.loads(row["limits_json"] or "{}"),
        "status": row["status"],
        "message": row["message"],
        "files": json.loads(row["files_json"] or "[]"),
        "total_bytes": row["total_bytes"],
        "file_count": row["file_count"],
        "archive": row["archive"],
        "has_password": bool(row["password_enc"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "finished_at": row["finished_at"],
    }
    if with_secret:
        data["password"] = crypto.decrypt(row["password_enc"] or "")
    return data


def add_log_pull_job(data: dict[str, Any]) -> dict[str, Any]:
    """创建日志拉取任务；password 以 crypto 加密落库，明文只存在于内存。

    推送上传这类"创建时即完成"的任务可以直接带 files/total_bytes/archive 等字段，
    这里统一走一次 update 补齐，避免两套 INSERT。
    """
    job_id = str(data.get("id") or uuid.uuid4().hex[:12])
    now = _now()
    with _db() as conn:
        conn.execute(
            "INSERT INTO log_pull_jobs(id, name, host, port, os_family, username, record_id, "
            "password_enc, transport, sources_json, limits_json, status, message, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                job_id,
                str(data.get("name") or ""),
                str(data.get("host") or "").strip(),
                int(data.get("port") or 22),
                str(data.get("os_family") or "auto"),
                str(data.get("username") or ""),
                str(data.get("record_id") or ""),
                crypto.encrypt(str(data.get("password") or "")),
                str(data.get("transport") or "auto"),
                json.dumps(data.get("sources") or [], ensure_ascii=False),
                json.dumps(data.get("limits") or {}, ensure_ascii=False),
                str(data.get("status") or "pending"),
                str(data.get("message") or ""),
                now, now,
            ),
        )
    extra = {k: v for k, v in data.items()
             if k in ("transport_used", "files", "total_bytes", "file_count",
                      "archive", "finished_at")}
    if extra:
        update_log_pull_job(job_id, **extra)
    return get_log_pull_job(job_id, with_secret=True)


def get_log_pull_job(job_id: str, with_secret: bool = False) -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute("SELECT * FROM log_pull_jobs WHERE id = ?",
                           (str(job_id or "").strip(),)).fetchone()
    return _to_log_pull_job(row, with_secret) if row else None


def list_log_pull_jobs(limit: int = 100, status: str = "") -> list[dict[str, Any]]:
    sql = "SELECT * FROM log_pull_jobs"
    args: tuple[Any, ...] = ()
    if status:
        sql += " WHERE status = ?"
        args = (status,)
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
    args = (*args, max(1, int(limit)))
    with _db() as conn:
        rows = conn.execute(sql, args).fetchall()
    return [_to_log_pull_job(r) for r in rows]


def update_log_pull_job(job_id: str, **fields: Any) -> None:
    """更新任务字段；password 传入明文时自动加密。"""
    if not fields:
        return
    fields = dict(fields)
    if "password" in fields:
        fields["password_enc"] = crypto.encrypt(str(fields.pop("password") or ""))
    if "sources" in fields:
        fields["sources_json"] = json.dumps(fields.pop("sources") or [], ensure_ascii=False)
    if "limits" in fields:
        fields["limits_json"] = json.dumps(fields.pop("limits") or {}, ensure_ascii=False)
    if "files" in fields:
        fields["files_json"] = json.dumps(fields.pop("files") or [], ensure_ascii=False)
    allowed = {"name", "host", "port", "os_family", "username", "password_enc", "transport",
               "transport_used", "record_id", "sources_json", "limits_json", "status", "message",
               "files_json", "total_bytes", "file_count", "archive", "finished_at"}
    cols = [c for c in fields if c in allowed]
    if not cols:
        return
    sets = ", ".join(f"{c} = ?" for c in cols) + ", updated_at = ?"
    params = (*[fields[c] for c in cols], _now(), str(job_id or "").strip())
    with _db() as conn:
        conn.execute(f"UPDATE log_pull_jobs SET {sets} WHERE id = ?", params)


def delete_log_pull_job(job_id: str) -> bool:
    with _db() as conn:
        cur = conn.execute("DELETE FROM log_pull_jobs WHERE id = ?",
                           (str(job_id or "").strip(),))
    return cur.rowcount > 0


def reset_log_pull_jobs(status_from: tuple[str, ...] = ("pending", "running")) -> int:
    """进程重启后把中断的任务复位为 failed，避免永远显示"采集中"。"""
    marks = ",".join("?" for _ in status_from)
    with _db() as conn:
        cur = conn.execute(
            f"UPDATE log_pull_jobs SET status='failed', "
            f"message='服务重启导致任务中断，请重试', updated_at=? WHERE status IN ({marks})",
            (_now(), *status_from))
    return cur.rowcount


def _dumps(value: Any) -> str:
    """机器档案里的 JSON 字段：dict/list 序列化，字符串原样保留。"""
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)




# ----------------------------- 售后技术支持案例 -----------------------------
#
# 录入格式（前端「售后技术支持 → 案例录入」的五个字段）：
#   日志 / 机型 / 系统版本 / 故障原因 / 解决
# 日志与解决过程往往很长，查询页按关键字在这五列里做 LIKE 全匹配，
# 机型与系统版本另外提供精确筛选项（数据源是库里已出现过的值）。

_SUPPORT_CASE_COLS = ("id, log_text, machine_model, os_version, fault_cause, "
                      "resolution, attachments, created_at, updated_at")


def _to_support_case(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "log_text": row["log_text"] or "",
        "machine_model": row["machine_model"] or "",
        "os_version": row["os_version"] or "",
        "fault_cause": row["fault_cause"] or "",
        "resolution": row["resolution"] or "",
        "attachments": json.loads(row["attachments"] or "[]"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_support_cases(keyword: str = "", machine_model: str = "",
                       os_version: str = "", limit: int = 200,
                       offset: int = 0) -> dict[str, Any]:
    """按关键字 / 机型 / 系统版本查案例，返回 {items, total}。

    关键字在日志、机型、系统版本、故障原因、解决五列里 OR LIKE，
    避免运维记不清该去哪一列搜。
    """
    where: list[str] = []
    params: list[Any] = []
    kw = (keyword or "").strip()
    if kw:
        like = f"%{kw}%"
        where.append("(" + " OR ".join(
            f"{col} LIKE ?" for col in
            ("log_text", "machine_model", "os_version", "fault_cause", "resolution")
        ) + ")")
        params.extend([like] * 5)
    model = (machine_model or "").strip()
    if model:
        where.append("machine_model = ?")
        params.append(model)
    osv = (os_version or "").strip()
    if osv:
        where.append("os_version = ?")
        params.append(osv)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    limit = max(1, min(int(limit or 200), 1000))
    offset = max(0, int(offset or 0))
    with _db() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) AS n FROM support_cases{clause}", params).fetchone()["n"]
        rows = conn.execute(
            f"SELECT {_SUPPORT_CASE_COLS} FROM support_cases{clause} "
            f"ORDER BY updated_at DESC, created_at DESC LIMIT ? OFFSET ?",
            (*params, limit, offset)).fetchall()
    return {"items": [_to_support_case(r) for r in rows], "total": total}


def get_support_case(case_id: str) -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute(
            f"SELECT {_SUPPORT_CASE_COLS} FROM support_cases WHERE id = ?",
            (case_id,)).fetchone()
    return _to_support_case(row) if row else None


def add_support_case(data: dict[str, Any]) -> dict[str, Any]:
    case_id = str(uuid.uuid4())
    now = _now()
    with _db() as conn:
        conn.execute(
            "INSERT INTO support_cases(id, log_text, machine_model, os_version, "
            "fault_cause, resolution, attachments, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                case_id,
                data["log_text"],
                data.get("machine_model", ""),
                data.get("os_version", ""),
                data["fault_cause"],
                data["resolution"],
                json.dumps(data.get("attachments") or [], ensure_ascii=False),
                now,
                now,
            ),
        )
    result = get_support_case(case_id)
    assert result is not None
    return result


def update_support_case(case_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    fields: dict[str, Any] = {"updated_at": _now()}
    for key in ("log_text", "machine_model", "os_version", "fault_cause", "resolution", "attachments"):
        if key in data:
            fields[key] = json.dumps(data[key], ensure_ascii=False) if key == "attachments" else data[key]
    cols = ", ".join(f"{k} = ?" for k in fields)
    with _db() as conn:
        conn.execute(f"UPDATE support_cases SET {cols} WHERE id = ?",
                     (*fields.values(), case_id))
    return get_support_case(case_id)


def delete_support_case(case_id: str) -> bool:
    with _db() as conn:
        cur = conn.execute("DELETE FROM support_cases WHERE id = ?", (case_id,))
    return cur.rowcount > 0


def support_case_filters() -> dict[str, list[str]]:
    """机型 / 系统版本的筛选项：库里已出现过的值（去重、排序、去掉空值）。"""
    out: dict[str, list[str]] = {"machine_model": [], "os_version": []}
    with _db() as conn:
        for key, col in (("machine_model", "machine_model"), ("os_version", "os_version")):
            rows = conn.execute(
                f"SELECT DISTINCT {col} AS v FROM support_cases "
                f"WHERE {col} IS NOT NULL AND TRIM({col}) <> '' "
                f"ORDER BY {col}").fetchall()
            out[key] = [r["v"] for r in rows]
    return out


# ----------------------------- 实施信息表 -----------------------------

_IMPLEMENTATION_COLS = (
    "id, project_name, customer_name, device_model, serial_number, os_version, "
    "implementation_type, status, owner, implemented_at, notes, attachments, hardware_json, "
    "created_at, updated_at"
)


def _to_implementation(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_name": row["project_name"] or "",
        "customer_name": row["customer_name"] or "",
        "device_model": row["device_model"] or "",
        "serial_number": row["serial_number"] or "",
        "os_version": row["os_version"] or "",
        "implementation_type": row["implementation_type"] or "",
        "status": row["status"] or "",
        "owner": row["owner"] or "",
        "implemented_at": row["implemented_at"] or "",
        "notes": row["notes"] or "",
        "attachments": json.loads(row["attachments"] or "{}"),
        "hardware": json.loads(row["hardware_json"] or "{}") or None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_implementation_records(keyword: str = "", limit: int = 500) -> list[dict[str, Any]]:
    where = ""
    params: list[Any] = []
    if keyword:
        where = " WHERE " + " OR ".join(
            f"{col} LIKE ?" for col in
            ("project_name", "customer_name", "device_model", "serial_number", "owner", "notes")
        )
        params.extend([f"%{keyword}%"] * 6)
    with _db() as conn:
        rows = conn.execute(
            f"SELECT {_IMPLEMENTATION_COLS} FROM implementation_records{where} "
            f"ORDER BY updated_at DESC LIMIT ?",
            (*params, max(1, min(int(limit), 2000))),
        ).fetchall()
    return [_to_implementation(row) for row in rows]


def get_implementation_record(record_id: str) -> Optional[dict[str, Any]]:
    with _db() as conn:
        row = conn.execute(
            f"SELECT {_IMPLEMENTATION_COLS} FROM implementation_records WHERE id = ?",
            (record_id,),
        ).fetchone()
    return _to_implementation(row) if row else None


def add_implementation_record(data: dict[str, Any]) -> dict[str, Any]:
    record_id = str(uuid.uuid4())
    now = _now()
    fields = (
        "project_name", "customer_name", "device_model", "serial_number", "os_version",
        "implementation_type", "status", "owner", "implemented_at", "notes",
    )
    values = [str(data.get(key) or "") for key in fields]
    with _db() as conn:
        conn.execute(
            "INSERT INTO implementation_records(id, project_name, customer_name, device_model, "
            "serial_number, os_version, implementation_type, status, owner, implemented_at, "
            "notes, attachments, hardware_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                record_id,
                *values,
                json.dumps(data.get("attachments") or {}, ensure_ascii=False),
                json.dumps(data.get("hardware") or {}, ensure_ascii=False),
                now,
                now,
            ),
        )
    result = get_implementation_record(record_id)
    assert result is not None
    return result


def update_implementation_record(record_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    fields: dict[str, Any] = {"updated_at": _now()}
    for key in (
        "project_name", "customer_name", "device_model", "serial_number", "os_version",
        "implementation_type", "status", "owner", "implemented_at", "notes", "attachments", "hardware",
    ):
        if key in data:
            value = data[key]
            if key in {"attachments", "hardware"}:
                fields[key] = json.dumps(value or {}, ensure_ascii=False)
            else:
                fields[key] = str(value or "")
    cols = ", ".join(f"{key} = ?" for key in fields)
    with _db() as conn:
        conn.execute(
            f"UPDATE implementation_records SET {cols} WHERE id = ?",
            (*fields.values(), record_id),
        )
    return get_implementation_record(record_id)


def delete_implementation_record(record_id: str) -> bool:
    with _db() as conn:
        cur = conn.execute("DELETE FROM implementation_records WHERE id = ?", (record_id,))
    return cur.rowcount > 0
