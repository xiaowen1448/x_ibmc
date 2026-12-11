"""装机「方案」：按系统镜像版本组织分区 / 网络 / 密码 / RAID / 脚本预览参数。

背景：原来只有一份全局默认值（``pxe_provision.*`` settings），
分区定义、root 密码、时区、DNS 全站共用。现场多系统混装时
（Ubuntu 24.04 要静态 IP + 自定义分区，CentOS 7 要 DHCP + 自动分区）
只能来回改全局值，容易改漏。

这里引入可命名的方案，每条方案声明适用的 ``os_type``（+ 可选 ``version``），
装机渲染时按优先级选一条，选不到就退回全局默认值——**没建方案时行为与以前一致**。

解析优先级（``resolve``）：

1. ``settings: pxe_provision.plan_bindings[os_type]`` 指定的方案
   （PXE 服务页「镜像版本选择」表里逐系统绑的那一列）
2. ``os_type`` 相同且 ``version`` 与镜像版本精确相等的方案
3. ``os_type`` 相同且 ``version`` 为空的方案（该系统通用）
4. ``is_default = 1`` 的方案
5. 都没有 → None，调用方用 ``profiles.defaults()``

密码以 ``crypto.encrypt`` 密文落库，对外只回 ``has_admin_password``。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from .. import storage

log = logging.getLogger("xibmc.pxe_local.install_plans")

# 方案与「镜像版本 → 方案」的绑定表都存在 settings 里
BINDING_KEY = "pxe_provision.plan_bindings"

_KNOWN_OS_TYPES = (
    "ubuntu", "debian", "centos", "rhel", "rocky", "almalinux", "kylin",
    "openeuler", "euler", "uos", "anolis", "fedora", "suse", "esxi",
    "windows", "windows-server", "generic",
)


# ------------------------------- 视图 -------------------------------

def public_view(row: dict[str, Any]) -> dict[str, Any]:
    """给前行的方案视图：解出 JSON 字段，密码只回 has_admin_password。"""
    out = {k: v for k, v in row.items() if k != "admin_password_enc"}
    out["has_admin_password"] = bool(row.get("admin_password_enc"))
    out["is_default"] = bool(row.get("is_default"))
    out["enabled"] = bool(row.get("enabled", 1))
    for key in ("partition_plan", "network", "raid_spec", "extra_params"):
        raw = row.get(f"{key}_json") or ""
        try:
            out[key] = json.loads(raw) if raw else None
        except (ValueError, TypeError):
            out[key] = None
    return out


# ------------------------------- 增删改 -------------------------------

def list_plans(os_type: str = "") -> list[dict[str, Any]]:
    return [public_view(r) for r in storage.list_pxe_install_plans(os_type)]


def get_plan(plan_id: int) -> Optional[dict[str, Any]]:
    row = storage.get_pxe_install_plan(int(plan_id))
    return public_view(row) if row else None


def save_plan(data: dict[str, Any]) -> dict[str, Any]:
    """新建 / 更新方案。``admin_password`` 留空表示保持原密码不变。"""
    from .. import partition as partition_mod

    payload = dict(data or {})
    plan = payload.get("partition_plan")
    if plan:
        errors = partition_mod.validate(plan)
        if errors:
            raise ValueError("分区定义不合法：" + "；".join(errors))

    plan_id = payload.get("id")
    existing = storage.get_pxe_install_plan(int(plan_id)) if plan_id else None
    if plan_id and existing is None:
        raise ValueError(f"方案不存在：{plan_id}")

    def field(key: str, fallback: Any = "") -> Any:
        """请求里带了就用请求的；没带（PUT 局部更新）就沿用原值。"""
        if key in payload and payload[key] is not None:
            return payload[key]
        return existing.get(key, fallback) if existing else fallback

    row: dict[str, Any] = {
        "name": str(field("name")).strip(),
        "os_type": normalize_os_type(field("os_type")),
        "version": str(field("version") or "").strip(),
        "enabled": bool(field("enabled", True)),
        "username": str(field("username") or ""),
        "timezone": str(field("timezone") or "Asia/Shanghai"),
        "dns": str(field("dns") or ""),
        "script_os_id": str(field("script_os_id") or ""),
        "partition_plan_json": _dumps(field("partition_plan")),
        "network_json": _dumps(field("network")),
        "raid_spec_json": _dumps(field("raid_spec")),
        "extra_params_json": _dumps(field("extra_params")),
    }
    if not row["name"]:
        raise ValueError("方案名称不能为空")
    if not row["os_type"]:
        raise ValueError("请选择适用系统（os_type）")
    # pxe_install_plans.name 有唯一约束，重名直接 insert 会抛 IntegrityError
    # （FastAPI 变成 500）。这里提前判掉，给出可读的 400。
    for other in storage.list_pxe_install_plans():
        if other.get("name") == row["name"] and int(other.get("id") or 0) != int(plan_id or 0):
            raise ValueError(f"方案名称已存在：{row['name']}")

    password = str(payload.get("admin_password") or "")
    if plan_id:
        if password:
            row["admin_password_enc"] = _encrypt(password)
        storage.update_pxe_install_plan(int(plan_id), row)
        saved = storage.get_pxe_install_plan(int(plan_id))
    else:
        row["admin_password_enc"] = _encrypt(password) if password else ""
        row["is_default"] = bool(payload.get("is_default"))
        new_id = storage.insert_pxe_install_plan(row)
        saved = storage.get_pxe_install_plan(new_id)
    if payload.get("is_default") and saved:
        storage.set_default_pxe_install_plan(int(saved["id"]))
        saved = storage.get_pxe_install_plan(int(saved["id"]))
    return public_view(saved or {})


def delete_plan(plan_id: int) -> bool:
    row = storage.get_pxe_install_plan(int(plan_id))
    if row is None:
        return False
    storage.delete_pxe_install_plan(int(plan_id))
    _drop_binding(int(plan_id))
    return True


def set_default(plan_id: int) -> Optional[dict[str, Any]]:
    if not storage.set_default_pxe_install_plan(int(plan_id)):
        return None
    return get_plan(int(plan_id))


# ------------------------------- 绑定表 -------------------------------

def bindings() -> dict[str, int]:
    """``{os_type: plan_id}``，来自 settings。"""
    raw = storage.get_setting(BINDING_KEY, "") or ""
    try:
        data = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        data = {}
    out: dict[str, int] = {}
    for key, value in (data or {}).items():
        try:
            out[str(key)] = int(value)
        except (TypeError, ValueError):
            continue
    return out


def save_bindings(mapping: dict[str, Any]) -> dict[str, int]:
    """保存镜像版本 → 方案绑定（只认已存在的方案 id）。"""
    existing = {int(r["id"]) for r in storage.list_pxe_install_plans()}
    cleaned: dict[str, int] = {}
    dropped: dict[str, Any] = {}
    for key, value in (mapping or {}).items():
        try:
            plan_id = int(value)
        except (TypeError, ValueError):
            dropped[str(key)] = value
            continue
        if plan_id in existing:
            cleaned[str(key)] = plan_id
        else:
            dropped[str(key)] = plan_id
    storage.set_setting(BINDING_KEY, json.dumps(cleaned, ensure_ascii=False))
    if dropped:
        # 静默丢弃会让「绑定莫名消失」无从查起：对应的方案已被删除，
        # 或从未保存成功（例如保存时接口报错）。落一条日志留痕。
        log.warning(
            "plan_bindings 丢弃 %d 条 %s：对应方案不存在（已被删除或从未保存成功）",
            len(dropped), dropped,
        )
    return cleaned


def _drop_binding(plan_id: int) -> None:
    current = bindings()
    kept = {k: v for k, v in current.items() if v != plan_id}
    if kept != current:
        storage.set_setting(BINDING_KEY, json.dumps(kept, ensure_ascii=False))


# ------------------------------- 解析 -------------------------------

def normalize_os_type(value: Any) -> str:
    """把各种写法的系统标识归一成方案的 ``os_type``。

    接受 ``ubuntu`` / ``ubuntu-24.04`` / ``Ubuntu Desktop`` / ``ubuntu-desktop``，
    统一取第一段；无法识别时原样返回（小写），避免把未知系统吞掉。
    """
    text = str(value or "").strip().lower()
    if not text:
        return ""
    head = text.replace("_", "-").split("-")[0].split(" ")[0]
    return head if head in _KNOWN_OS_TYPES else text


def os_type_from_os_id(os_id: Any) -> tuple[str, str]:
    """档案里的 ``os_id`` → ``(os_type, version)``，用于选装机方案。

    ``os_id`` 可能是 catalog id（``ubuntu-24.04``）、``pxe_isos`` 的自增 id，
    或发行派名（``openeuler``）。version 只在能明确切出来时才给，
    切不出来就返回空串——解析会退到「该系统通用」的那条方案。
    """
    from ..catalog.os_images import get_os

    text = str(os_id or "").strip()
    if not text:
        return "", ""

    if text.isdigit():
        rec = storage.get_pxe_iso(int(text))
        if rec:
            family = normalize_os_type(rec.get("os_family"))
            version = str(rec.get("version") or rec.get("os_variant") or "").strip()
            return family, version

    entry = get_os(text)
    if entry:
        return normalize_os_type(entry.get("id") or entry.get("family")), _version_from_text(text)

    return normalize_os_type(text), _version_from_text(text)


def _version_from_text(text: str) -> str:
    """``ubuntu-24.04`` → ``24.04``；``windows-server-2012`` → ``''``（不以数字开头）。"""
    parts = text.replace("_", "-").split("-")
    if len(parts) < 2:
        return ""
    tail = "-".join(parts[1:])
    return tail if tail[:1].isdigit() else ""


def resolve(os_type: str, version: str = "") -> Optional[dict[str, Any]]:
    """按优先级给 ``os_type`` / ``version`` 选一条方案；没有则 None。"""
    os_type = (os_type or "").strip().lower()
    version = (version or "").strip()
    if not os_type:
        return None

    # 1. 页面显式绑定
    bound = bindings().get(os_type)
    if bound:
        row = storage.get_pxe_install_plan(bound)
        if row and row.get("enabled", 1):
            return public_view(row)

    rows = storage.list_pxe_install_plans(os_type)
    rows = [r for r in rows if r.get("enabled", 1)]

    # 2. 版本精确匹配
    if version:
        want = version.strip().lower()
        for row in rows:
            if str(row.get("version") or "").strip().lower() == want:
                return public_view(row)

    # 3. 该系统通用（version 为空）
    for row in rows:
        if not str(row.get("version") or "").strip():
            return public_view(row)

    # 4. 全局默认方案
    default = storage.get_default_pxe_install_plan()
    if default and default.get("enabled", 1):
        return public_view(default)
    return None


def effective(os_type: str, version: str = "") -> dict[str, Any]:
    """合并方案与全局默认值，返回装机渲染要用的参数。

    方案里为空的字段回落到 ``profiles.defaults()``；没有任何方案时
    结果就是全局默认值本身（与引入方案前完全一致）。
    """
    from . import profiles

    base = profiles.defaults()
    plan = resolve(os_type, version)
    if not plan:
        return base

    merged = dict(base)
    if plan.get("partition_plan"):
        merged["partition_plan"] = plan["partition_plan"]
        merged["partition_method"] = (
            "structured"
            if plan["partition_plan"].get("partitions")
            else plan["partition_plan"].get("method", "automatic")
        )
    password = plan_password(int(plan["id"]))
    if password:
        merged["admin_password"] = password
    if plan.get("username"):
        merged["username"] = plan["username"]
    if plan.get("timezone"):
        merged["timezone"] = plan["timezone"]
    if plan.get("dns"):
        merged["dns"] = plan["dns"]
    if plan.get("extra_params"):
        merged["extra_params"] = {
            **(merged.get("extra_params") or {}),
            **plan["extra_params"],
        }
    merged["plan_id"] = plan.get("id")
    merged["plan_name"] = plan.get("name")
    merged["plan_network"] = plan.get("network") or None
    merged["plan_raid_spec"] = plan.get("raid_spec") or None
    return merged


def plan_password(plan_id: int) -> str:
    """方案里的 root 密码明文（仅内部渲染用，绝不经接口返回）。"""
    row = storage.get_pxe_install_plan(int(plan_id))
    if not row:
        return ""
    return _decrypt(row.get("admin_password_enc") or "")


# ------------------------------- 应答文件落地 -------------------------------

def answer_file(plan_id: int, iso_id: Optional[int] = None,
                image_key: str = "", hostname: str = "") -> Optional[str]:
    """把方案渲染成无人值守应答文件并写进 ``unattended`` 目录，返回文件名。

    菜单渲染层（``menu_template``）在条目绑了方案却没显式指定
    应答文件时调它——否则「装机方案 → 无人值守脚本」这条链要靠人手点一次
    「生成脚本」，漏点的条目就还是家族默认的静态文件，现场表现就是
    「有自己的安装页面，但无人值守不生效」。

    产物按镜像版本命名（``alma-9-alma.ks`` / ``ubuntu-24.04-user-data``），
    多版本镜像各挂各的，互不覆盖；已存在且比方案新就直接复用，避免每次
    客户端引导都重渲染一遍。
    """
    from . import profiles
    from .service import UNATTENDED_ROOT
    from .. import unattended as unattended_mod

    plan = get_plan(int(plan_id))
    if plan is None:
        return None
    os_type = str(plan.get("os_type") or "")
    version = str(plan.get("version") or "")
    cfg = effective(os_type, version)

    # os_id：优先调用方给的镜像版本，其次方案自己记的目标镜像
    os_id = (image_key or "").strip().strip("/")
    if not os_id and iso_id:
        rec = storage.get_pxe_iso(int(iso_id))
        os_id = str((rec or {}).get("extracted_dir") or "").strip().strip("/")
    if not os_id:
        os_id = str(plan.get("script_os_id") or "").strip()
    if not os_id:
        os_id = f"{os_type}-{version}" if version else os_type
    os_id = profiles.resolve_os_id(os_id) or os_id
    if not os_id:
        return None

    suffix = {"kickstart": "ks", "preseed": "preseed.cfg",
              "autoinstall": "user-data", "autounattend": "autounattend.xml",
              "autoyast": "autoinst.xml"}.get("", "ks")
    try:
        probe = unattended_mod.generate_unattended_config(
            os_id=os_id, hostname=hostname or f"host-{os_id}",
            admin_password=cfg["admin_password"], network={"dhcp": True},
            partition=cfg.get("partition_plan") or {"method": "automatic"},
            timezone=cfg["timezone"], extra_params=cfg.get("extra_params") or {},
            persist=False, username=cfg.get("username") or "", base_url="")
        suffix = {"kickstart": "ks", "preseed": "preseed.cfg",
                  "autoinstall": "user-data", "autounattend": "autounattend.xml",
                  "autoyast": "autoinst.xml"}.get(
            probe.get("config_type", ""), "ks")
    except Exception as exc:  # noqa: BLE001 - 探测失败不影响主渲染路径
        log.debug("方案 %s 应答文件类型探测失败：%s", plan_id, exc)

    stem = (image_key or os_id or "host").replace("/", "-")
    filename = f"{stem}-{suffix}"
    target = UNATTENDED_ROOT / filename
    try:
        UNATTENDED_ROOT.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            # 方案改动过才重渲染：菜单每次客户端引导都会走这里
            updated = str(plan.get("updated_at") or "")
            if not updated or target.stat().st_mtime >= _parse_ts(updated):
                return filename
        result = unattended_mod.generate_unattended_config(
            os_id=os_id, hostname=hostname or f"host-{os_id}",
            admin_password=cfg["admin_password"], network={"dhcp": True},
            partition=cfg.get("partition_plan") or {"method": "automatic"},
            timezone=cfg["timezone"], extra_params=cfg.get("extra_params") or {},
            persist=False, username=cfg.get("username") or "", base_url="")
        target.write_text(result["config_content"], encoding="utf-8")
        return filename
    except Exception as exc:  # noqa: BLE001 - 落盘失败就按没生成处理
        log.warning("方案 %s 应答文件落地失败：%s", plan_id, exc)
        return None


def _parse_ts(text: str) -> float:
    """ISO 时间串 → epoch 秒；解析不了返回 0（当作"需要重渲染"）。"""
    from datetime import datetime, timezone

    raw = str(text or "").strip()
    if not raw:
        return 0.0
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(
            timezone.utc).timestamp()
    except ValueError:
        return 0.0


# ------------------------------- 内部 -------------------------------

def _dumps(value: Any) -> str:
    if value in (None, "", {}, []):
        return ""
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return ""


def _encrypt(password: str) -> str:
    if not password:
        return ""
    try:
        from .. import crypto
        return crypto.encrypt(password)
    except Exception:  # noqa: BLE001 - 加密不可用时退回明文，至少功能不坏
        return password


def _decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        from .. import crypto
        return crypto.decrypt(token)
    except Exception:  # noqa: BLE001
        return token
