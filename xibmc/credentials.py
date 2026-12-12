"""厂商默认凭据管理：iBMC 带外账号密码 + BIOS 密码。

按厂商集中配置默认凭据，供扫描入库、接口测试、总览页操作统一兜底使用，
避免每台设备手工输入账号密码。密码使用 crypto 加密后存入 settings 表。

内置出厂默认值（用户未配置时生效）：
    浪潮   admin / admin
    超聚变 Administrator / Admin@9000
    华为   Administrator / Admin@9000
"""

from __future__ import annotations

import json
from typing import Any

from . import crypto, storage

# 设置表键名
_KEY_IBMC = "defaults.vendor_credentials"
_KEY_BIOS = "defaults.vendor_bios_passwords"
_KEY_ACCOUNTS = "defaults.accounts"
_KEY_OS_PASSWORD = "defaults.os_password"

# 操作系统（装机）默认密码的出厂兜底值：未配置时沿用历史默认，保持行为不变
DEFAULT_OS_PASSWORD = "Admin@123"

# 出厂默认带外凭据（可被用户配置覆盖）
BUILTIN_CREDS: dict[str, dict[str, str]] = {
    "inspur": {"username": "admin", "password": "admin", "label": "浪潮"},
    "xfusion": {"username": "Administrator", "password": "Admin@9000", "label": "超聚变"},
    "huawei": {"username": "Administrator", "password": "Admin@9000", "label": "华为"},
    "lenovo": {"username": "ADMIN", "password": "PASS", "label": "Lenovo"},
    "h3c": {"username": "admin", "password": "Password00", "label": "H3C"},
    "dell": {"username": "root", "password": "calvin", "label": "Dell"},
    "generic": {"username": "", "password": "", "label": "通用/未知"},
    "mock": {"username": "admin", "password": "admin", "label": "Mock 模拟器"},
}

# 厂商展示名（前端下拉用）
VENDOR_LABELS: dict[str, str] = {
    "inspur": "浪潮",
    "xfusion": "超聚变",
    "huawei": "华为",
    "lenovo": "Lenovo",
    "h3c": "H3C",
    "dell": "Dell",
    "generic": "通用/未知",
    "ipmi": "IPMI 通用",
    "mock": "Mock 模拟器",
}

# 候选凭据顺序：认证失败时依次尝试（浪潮老版本认证失败返回 500，无法预判）
_FALLBACK_ORDER = ("inspur", "xfusion", "huawei", "lenovo", "h3c", "dell", "generic")


# ------------------------------ 读写 ------------------------------

def _load_raw(key: str) -> dict[str, Any]:
    """从 settings 读取 JSON 配置；损坏或不存在时返回空字典。"""
    raw = storage.get_setting(key, "")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def _save_raw(key: str, data: dict[str, Any]) -> None:
    storage.set_setting(key, json.dumps(data, ensure_ascii=False))


def get_vendor_credentials() -> dict[str, dict[str, str]]:
    """返回全部厂商的默认带外凭据（明文密码，仅供服务端内部使用）。

    以出厂默认为基线，叠加用户自定义配置；用户只填用户名时保留默认密码。
    密码在 settings 中以加密形式存放，读取时解密。
    """
    custom = _load_raw(_KEY_IBMC)
    out: dict[str, dict[str, str]] = {}

    def merge(vendor: str, saved: dict[str, Any], base: dict[str, str]) -> dict[str, str]:
        username = saved.get("username")
        if username is None:
            username = base.get("username", "")
        enc = saved.get("password_enc")
        if enc is None:
            password = base.get("password", "")
        else:
            password = crypto.decrypt(enc)
        return {
            "username": username or "",
            "password": password or "",
            "label": VENDOR_LABELS.get(vendor, base.get("label", vendor)),
            "customized": bool(saved),
        }

    for vendor, base in BUILTIN_CREDS.items():
        saved = custom.get(vendor)
        out[vendor] = merge(vendor, saved if isinstance(saved, dict) else {}, base)
    # 兼容用户配置了内置清单之外的厂商
    for vendor, saved in custom.items():
        if vendor in out or not isinstance(saved, dict):
            continue
        out[vendor] = merge(vendor, saved, {"username": "", "password": "", "label": vendor})
    return out


def save_vendor_credentials(payload: dict[str, Any]) -> dict[str, dict[str, str]]:
    """保存厂商默认凭据（密码加密落库）。

    payload 形如 {"inspur": {"username": "admin", "password": "admin"}, ...}
    - 密码字段缺省或为 None：保持原值不变
    - 密码为空字符串：清除自定义密码（回退到内置默认）
    """
    current = _load_raw(_KEY_IBMC)
    for vendor, cred in (payload or {}).items():
        if not isinstance(cred, dict):
            continue
        entry = dict(current.get(vendor) or {})
        if "username" in cred:
            entry["username"] = (cred.get("username") or "").strip()
        if cred.get("password") is not None:
            pw = str(cred["password"])
            if pw:
                entry["password_enc"] = crypto.encrypt(pw)
            else:
                entry.pop("password_enc", None)
        if entry:
            current[vendor] = entry
    _save_raw(_KEY_IBMC, current)
    return get_vendor_credentials()


def get_bios_passwords() -> dict[str, str]:
    """返回各厂商 BIOS 密码（明文，供无人值守/BIOS 改密流程使用）。"""
    custom = _load_raw(_KEY_BIOS)
    out: dict[str, str] = {}
    for vendor, entry in custom.items():
        if isinstance(entry, dict):
            out[vendor] = crypto.decrypt(entry.get("password_enc") or "")
        else:
            out[vendor] = crypto.decrypt(str(entry or ""))
    return out


def save_bios_passwords(payload: dict[str, Any]) -> dict[str, str]:
    """保存各厂商 BIOS 密码（加密落库）；值为 None 表示保持不变，空串表示清除。"""
    current = _load_raw(_KEY_BIOS)
    for vendor, pw in (payload or {}).items():
        if pw is None:
            continue
        pw = str(pw)
        if pw:
            current[vendor] = {"password_enc": crypto.encrypt(pw)}
        else:
            current.pop(vendor, None)
    _save_raw(_KEY_BIOS, current)
    return get_bios_passwords()


def reset_vendor_credentials(vendors: list[str] | None = None) -> dict[str, dict[str, str]]:
    """清除自定义凭据，恢复出厂默认。

    vendors 为 None 时清除全部；否则只清除指定厂商。
    直接删除自定义条目（而不是把内置值写回），这样 customized 标记才会正确归位。
    """
    custom = _load_raw(_KEY_IBMC)
    targets = list(custom.keys()) if vendors is None else [v for v in vendors if v in custom]
    for vendor in targets:
        custom.pop(vendor, None)
    _save_raw(_KEY_IBMC, custom)
    return get_vendor_credentials()


def bios_password(vendor: str) -> str:
    """取某厂商 BIOS 密码；未配置时回退到带外密码（多数机型一致）。"""
    pw = get_bios_passwords().get(vendor)
    if pw:
        return pw
    creds = get_vendor_credentials().get(vendor) or {}
    return creds.get("password") or ""


# ------------------------------ 自定义账户 ------------------------------
# 厂商默认凭据之外，允许再登记若干「账户」：
#   scope=ibmc → 参与 BMC 登录的候选凭据（认证失败时自动回退尝试）
#   scope=os   → 作为操作系统（装机 root/管理员）密码候选
# 账户按 added 顺序保存，密码与厂商凭据同一套加密。

# scope 合法值
ACCOUNT_SCOPES = ("ibmc", "os")


def get_accounts() -> list[dict[str, Any]]:
    """返回全部自定义账户（含明文密码，仅供服务端内部使用）。

    每条形如 {"id","username","password","scope","vendor","note"}；
    数据损坏时静默跳过，避免整个凭据页打不开。
    """
    raw = _load_raw(_KEY_ACCOUNTS)
    items = raw.get("items")
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for idx, entry in enumerate(items):
        if not isinstance(entry, dict):
            continue
        scope = entry.get("scope")
        out.append({
            "id": entry.get("id") or f"acct-{idx}",
            "username": entry.get("username") or "",
            "password": crypto.decrypt(entry.get("password_enc") or ""),
            "scope": scope if scope in ACCOUNT_SCOPES else "ibmc",
            "vendor": entry.get("vendor") or "",
            "system_type": entry.get("system_type") or ("linux" if scope == "os" else ""),
            "distro": entry.get("distro") or ("generic" if scope == "os" else ""),
            "note": entry.get("note") or "",
        })
    return out


def _next_account_id(items: list[Any]) -> str:
    """生成不与现有账户冲突的 id。"""
    used = {
        str(e.get("id")) for e in items if isinstance(e, dict) and e.get("id")
    }
    seq = len(items) + 1
    while f"acct-{seq}" in used:
        seq += 1
    return f"acct-{seq}"


def add_account(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """新增一个账户；用户名与密码为必填。

    payload: {"username","password","scope"("ibmc"|"os"),"vendor","note"}
    返回新增后的账户列表（含明文密码）。
    """
    if not isinstance(payload, dict):
        raise ValueError("账户信息必须是对象")
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    if not username or not password:
        raise ValueError("用户名与密码不能为空")
    scope = payload.get("scope")
    scope = scope if scope in ACCOUNT_SCOPES else "ibmc"

    current = _load_raw(_KEY_ACCOUNTS)
    items = current.get("items")
    if not isinstance(items, list):
        items = []
    items.append({
        "id": _next_account_id(items),
        "username": username,
        "password_enc": crypto.encrypt(password),
        "scope": scope,
        "vendor": str(payload.get("vendor") or "").strip(),
        "system_type": str(payload.get("system_type") or ("linux" if scope == "os" else "")).strip(),
        "distro": str(payload.get("distro") or ("generic" if scope == "os" else "")).strip(),
        "note": str(payload.get("note") or "").strip(),
    })
    _save_raw(_KEY_ACCOUNTS, {"items": items})
    return get_accounts()


def update_account(account_id: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    """修改指定账户；密码为 None 或缺省时保持原值，空串表示清空。"""
    if not isinstance(payload, dict):
        raise ValueError("账户信息必须是对象")
    current = _load_raw(_KEY_ACCOUNTS)
    items = current.get("items")
    if not isinstance(items, list):
        items = []
    for entry in items:
        if not isinstance(entry, dict) or entry.get("id") != account_id:
            continue
        if "username" in payload:
            username = str(payload.get("username") or "").strip()
            if not username:
                raise ValueError("用户名不能为空")
            entry["username"] = username
        if "password" in payload and payload.get("password") is not None:
            pw = str(payload.get("password"))
            if pw:
                entry["password_enc"] = crypto.encrypt(pw)
            else:
                entry["password_enc"] = ""
        if "scope" in payload and payload.get("scope") in ACCOUNT_SCOPES:
            entry["scope"] = payload["scope"]
        if "vendor" in payload:
            entry["vendor"] = str(payload.get("vendor") or "").strip()
        if "system_type" in payload:
            entry["system_type"] = str(payload.get("system_type") or "").strip()
        if "distro" in payload:
            entry["distro"] = str(payload.get("distro") or "").strip()
        if "note" in payload:
            entry["note"] = str(payload.get("note") or "").strip()
        _save_raw(_KEY_ACCOUNTS, {"items": items})
        return get_accounts()
    raise KeyError(f"账户不存在：{account_id}")


def delete_account(account_id: str) -> list[dict[str, Any]]:
    """删除指定账户；不存在时静默返回当前列表。"""
    current = _load_raw(_KEY_ACCOUNTS)
    items = current.get("items")
    if not isinstance(items, list):
        items = []
    items = [
        e for e in items
        if not (isinstance(e, dict) and e.get("id") == account_id)
    ]
    _save_raw(_KEY_ACCOUNTS, {"items": items})
    return get_accounts()


def account_creds(scope: str = "ibmc", vendor: str = "") -> list[tuple[str, str]]:
    """按用途取账户凭据（用户名、密码），用于并入候选列表。

    vendor 非空时优先返回绑定该厂商或未绑定厂商的账户。
    """
    out: list[tuple[str, str]] = []
    for acct in get_accounts():
        if acct["scope"] != scope:
            continue
        if vendor and acct["vendor"] and acct["vendor"] != vendor:
            continue
        if acct["username"] and acct["password"]:
            out.append((acct["username"], acct["password"]))
    return out


# ------------------------------ 操作系统密码 ------------------------------
# 装机（无人值守）用的 root/管理员密码：
#   1) 请求显式传入 → 用请求值
#   2) 否则用「默认密码」页配置的操作系统密码
#   3) 都没有 → 出厂兜底 DEFAULT_OS_PASSWORD（保持历史行为）
# 与 pxe_local.profiles 的全局装机默认值同源：profiles 存的是 PXE 装机档案，
# 这里存的是凭据页维护的系统级密码，取值时以凭据页为准、profiles 兜底。

def get_os_password() -> str:
    """返回操作系统（装机）默认密码明文；未配置时返回空串。"""
    raw = _load_raw(_KEY_OS_PASSWORD)
    enc = raw.get("password_enc")
    if not enc:
        return ""
    return crypto.decrypt(str(enc)) or ""


def save_os_password(password: str | None) -> str:
    """保存操作系统密码；None 表示保持不变，空串表示清除。返回保存后的值。"""
    if password is None:
        return get_os_password()
    pw = str(password)
    if pw:
        _save_raw(_KEY_OS_PASSWORD, {"password_enc": crypto.encrypt(pw)})
    else:
        _save_raw(_KEY_OS_PASSWORD, {})
    return get_os_password()


def resolve_os_password(explicit: str = "") -> str:
    """解析装机实际使用的操作系统密码。

    优先级：显式传入 → 凭据页配置 → PXE 装机档案默认值 → 出厂兜底。
    """
    if explicit:
        return explicit
    configured = get_os_password()
    if configured:
        return configured
    try:
        from .pxe_local import profiles
        archived = profiles.defaults().get("admin_password") or ""
        if archived:
            return archived
    except Exception:  # noqa: BLE001 - profiles 不可用时不该阻断装机
        pass
    return DEFAULT_OS_PASSWORD


def os_account_creds(vendor: str = "") -> list[tuple[str, str]]:
    """系统级候选账号密码：scope=os 的账户 + 操作系统默认密码。"""
    out = account_creds("os", vendor)
    pw = resolve_os_password()
    if pw:
        out.append(("root", pw))
        out.append(("Administrator", pw))
    return out


# ------------------------------ 凭据解析 ------------------------------

# 候选列表里自定义账户的数量上限。
# 老版本 BMC（如浪潮 ISBMC）HTTPS 并发连接上限很低，凭据回退会成倍增加建连次数，
# 因此账户只作为「厂商默认凭据失败后」的补充候选，并限制总数。
MAX_ACCOUNT_CANDIDATES = 5


def _account_candidates(vendor: str) -> list[tuple[str, str]]:
    """自定义账户候选，按相关性排序后截断到上限。

    顺序：绑定该厂商的账户 → 未绑定厂商的账户 → 绑定其它厂商的账户。
    账户排在厂商默认凭据之后，因此常规路径（默认凭据一次成功）不会多建连接。
    """
    bound: list[tuple[str, str]] = []
    unbound: list[tuple[str, str]] = []
    other: list[tuple[str, str]] = []
    for acct in get_accounts():
        if acct["scope"] != "ibmc":
            continue
        pair = (acct["username"], acct["password"])
        if not pair[0] or not pair[1]:
            continue
        if not acct["vendor"]:
            unbound.append(pair)
        elif vendor and acct["vendor"] == vendor:
            bound.append(pair)
        else:
            other.append(pair)

    ordered: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for pair in bound + unbound + other:
        if pair not in seen:
            seen.add(pair)
            ordered.append(pair)
    return ordered[:MAX_ACCOUNT_CANDIDATES]


def creds_for(vendor: str) -> tuple[str, str]:
    """返回指定厂商的默认带外账号密码。"""
    cred = get_vendor_credentials().get(vendor) or {}
    return cred.get("username") or "", cred.get("password") or ""


def resolve(record: dict[str, Any], password: str = "") -> tuple[str, str]:
    """为一条 BMC 记录解析实际使用的账号密码。

    优先级：记录自带（用户显式填写/库中已存）→ 厂商默认凭据。
    """
    vendor = record.get("vendor") or ""
    username = record.get("username") or ""
    if not password:
        password = record.get("password") or ""
    if username and password:
        return username, password
    du, dp = creds_for(vendor)
    return username or du, password or dp


def candidate_creds(vendor: str) -> list[tuple[str, str]]:
    """返回按优先级排序的候选凭据列表，用于认证失败时自动回退尝试。

    浪潮老版本 ISBMC 在凭据错误时返回 HTTP 500 而非 401，无法凭响应码预判，
    因此对 vendor 不确定（generic）的记录依次尝试各厂商默认凭据。
    """
    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []

    def push(u: str, p: str) -> None:
        if u and p and (u, p) not in seen:
            seen.add((u, p))
            out.append((u, p))

    u, p = creds_for(vendor)
    push(u, p)
    if vendor in ("", "generic"):
        for v in _FALLBACK_ORDER:
            cu, cp = creds_for(v)
            push(cu, cp)
    for au, ap in _account_candidates(vendor):
        push(au, ap)
    return out


def candidates_for_record(record: dict[str, Any]) -> list[tuple[str, str]]:
    """为一条 BMC 记录生成候选凭据（记录自带优先，其次厂商默认，再回退各厂商）。

    - 记录同时有用户名和密码：视为用户显式指定，只用这一组，不做回退
    - 记录只有用户名：用该用户名 + 厂商默认密码
    - 记录都没有：按厂商默认；vendor 为 generic 时依次尝试浪潮/超聚变/华为
    """
    username = record.get("username") or ""
    password = record.get("password") or ""
    vendor = record.get("vendor") or "generic"

    if username and password:
        return [(username, password)]

    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []

    def push(u: str, p: str) -> None:
        if u and p and (u, p) not in seen:
            seen.add((u, p))
            out.append((u, p))

    du, dp = creds_for(vendor)
    push(username or du, password or dp)
    if vendor in ("", "generic"):
        for v in _FALLBACK_ORDER:
            cu, cp = creds_for(v)
            push(username or cu, cp)
    for au, ap in _account_candidates(vendor):
        push(au, ap)
    return out


def candidates_for(vendor: str, username: str = "") -> list[tuple[str, str]]:
    """接口测试用的候选凭据：可指定账号，密码按厂商默认依次尝试。

    - username 为空：等价于 candidate_creds(vendor)
    - username 指定：优先用「该账号 + 该厂商默认密码」，再补充该厂商默认账号，
      最后（vendor 为 generic 时）回退到各厂商默认凭据
    """
    if not username:
        return candidate_creds(vendor)

    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []

    def push(u: str, p: str) -> None:
        if u and p and (u, p) not in seen:
            seen.add((u, p))
            out.append((u, p))

    du, dp = creds_for(vendor)
    push(username, dp)
    push(du, dp)
    if vendor in ("", "generic"):
        for v in _FALLBACK_ORDER:
            cu, cp = creds_for(v)
            push(username, cp)
            push(cu, cp)
    for au, ap in _account_candidates(vendor):
        push(au, ap)
    return out


# ------------------------------ 解析结果缓存 ------------------------------
# host → (vendor, username, password)
#
# 老版本 BMC（如浪潮 NF5280M5 的 ISBMC 4.27.x）HTTPS 并发连接上限很低，
# 反复建连会打满连接，导致后续请求 TLS 握手被中断（UNEXPECTED_EOF_WHILE_READING）。
# 凭据回退本身会成倍增加建连次数，因此把「已验证成功」的凭据缓存在运行期，
# 同一台设备的后续操作直接复用，不再重试全部候选。
_RESOLVED: dict[str, tuple[str, str, str]] = {}


def remember(host: str, vendor: str, username: str, password: str) -> None:
    """记住某台设备已验证成功的凭据（仅存内存，不落库）。"""
    if host and username and password:
        _RESOLVED[host] = (vendor or "", username, password)


def known(host: str) -> tuple[str, str, str] | None:
    """取回某台设备已验证成功的凭据；无缓存时返回 None。"""
    return _RESOLVED.get(host)


def forget(host: str | None = None) -> None:
    """清除凭据缓存：指定 host 清单台，缺省清空全部。

    默认密码配置被修改后必须调用，避免继续用旧凭据建连。
    """
    if host is None:
        _RESOLVED.clear()
    else:
        _RESOLVED.pop(host, None)


def candidates_for_host(host: str, vendor: str, username: str = "") -> list[tuple[str, str]]:
    """带缓存的候选凭据：命中缓存时只返回已验证的那一组，避免重复建连。

    缓存按「host + 厂商」匹配：调用方显式换用另一厂商（如接口测试页切换厂商下拉）时，
    必须按新厂商重新解析，不能沿用旧厂商已验证的凭据，否则切换厂商不会真正换密码。
    """
    cached = known(host)
    if cached:
        cv, cu, cp = cached
        requested = vendor or "generic"
        # 仅当缓存的厂商与本次请求一致（或本次未指定厂商）时复用缓存
        vendor_match = requested in ("", "generic") or cv == requested
        # 调用方显式指定了不同账号时，尊重调用方（不套用缓存）
        if vendor_match and (not username or username == cu):
            return [(cu, cp)]
    return candidates_for(vendor, username)
