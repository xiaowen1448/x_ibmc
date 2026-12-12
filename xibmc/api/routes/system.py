"""系统与知识库接口。

  /health        健康检查
  /vendors       厂商能力矩阵（含显示名与默认扫描端口）
  /models        机型库
  /os-catalog    操作系统镜像库
  /images        ISO 目录中的可用镜像
"""

from __future__ import annotations

import html as html_mod
import json
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response

from ... import config, credentials, discovery, pxe as pxe_svc, registry, storage, unattended, preos
from ...catalog import OS_CATALOG, by_family, family_list, get_model, model_list

router = APIRouter()

# SPA 入口挂在根路径（无 /api 前缀），必须早于 app.py 里的 StaticFiles 挂载
# 注册，否则永远走不到这里。见 routes/__init__.py。
index_router = APIRouter()

# dist/index.html 里两处构建期烤死的标题：浏览器标签 + 启动遮罩文字。
# 两者都来自 .env 的 VITE_APP_TITLE，重新构建前端才会变——而品牌是运行期
# 配置（/api/settings/ui），于是"改了品牌、刷新还是旧名字"。
_HTML_TITLE_RE = re.compile(r"(<title>)([^<]*)(</title>)", re.IGNORECASE)
_SPLASH_TITLE_RE = re.compile(r'(<div class="title">)([^<]*)(</div>)')

_VENDOR_LABELS = {
    "huawei": "华为 iBMC",
    "inspur": "浪潮 iBMC",
    "xfusion": "超聚变 iBMC",
    "lenovo": "Lenovo XClarity",
    "h3c": "H3C HDM",
    "dell": "Dell iDRAC",
    "generic": "通用 Redfish",
    "ipmi": "IPMI 兜底",
    "mock": "mock（模拟器）",
}


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/vendors")
async def vendors() -> dict[str, Any]:
    """厂商能力矩阵，附带显示名与默认扫描端口。"""
    matrix = registry.vendor_matrix()
    for name, info in matrix.items():
        info["label"] = _VENDOR_LABELS.get(name, name)
        info["ports"] = discovery.vendor_ports(name)
        du, dp = registry.default_creds(name)
        # 仅暴露默认用户名与是否有默认密码；密码值绝不下发到前端
        info["default_username"] = du
        info["has_default_password"] = bool(dp)
    return matrix


@router.get("/models")
async def list_models() -> list[dict[str, Any]]:
    """机型库精简列表。"""
    return model_list()


@router.get("/models/{key}")
async def model_detail(key: str) -> dict[str, Any]:
    """机型完整配置（规格 / RAID 卡 / 网卡 / 支持系统 / 注意事项）。"""
    entry = get_model(key)
    if not entry:
        raise HTTPException(status_code=404, detail="机型不存在")
    return entry


@router.get("/os-catalog")
async def os_catalog() -> dict[str, Any]:
    """主流操作系统镜像库（按家族分组）。"""
    return {"families": family_list(), "grouped": by_family(), "count": len(OS_CATALOG)}


@router.get("/images")
async def list_images() -> dict[str, Any]:
    """列出 ISO 目录下可用的镜像文件（目录可在 PXE 配置页设置）。"""
    isos = pxe_svc.list_isos()
    return {
        "dir": str(pxe_svc.iso_dir()),
        "count": len(isos),
        "images": [{"name": i["name"], "size_gb": i["size_gb"], "path": i.get("path", "")} for i in isos],
    }


@router.get("/images/local")
async def list_local_images(search_paths: str = "") -> dict[str, Any]:
    """列出本地文件系统中的 ISO 镜像。
    
    Args:
        search_paths: 搜索路径列表（逗号分隔），默认为常见位置
    """
    paths = [p.strip() for p in search_paths.split(",") if p.strip()] if search_paths else None
    isos = pxe_svc.list_local_isos(paths)
    return {
        "count": len(isos),
        "images": isos,
        "search_paths": paths or ["默认搜索路径"],
    }


@router.post("/images/copy-local")
async def copy_local_image(payload: dict[str, Any]) -> dict[str, Any]:
    """将本地 ISO 文件复制到 ISO 服务目录。
    
    Request Body:
        local_path: 本地 ISO 文件路径
    """
    local_path = payload.get("local_path")
    if not local_path:
        raise HTTPException(status_code=400, detail="必须提供 local_path 参数")
    
    try:
        result = pxe_svc.copy_local_iso_to_service(local_path)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"复制失败：{exc}") from exc


# ------------------------------ PXE / 系统配置 ------------------------------

@router.get("/settings/pxe")
async def get_pxe_settings() -> dict[str, Any]:
    """获取 PXE 配置：ISO 目录、媒体基础 URL、可用镜像列表。"""
    return {
        "iso_dir": str(pxe_svc.iso_dir()),
        "media_base_url": pxe_svc.media_base_url(),
        "default_iso_dir": str(config.ISO_DIR),
        "images": pxe_svc.list_isos(),
    }


@router.put("/settings/pxe")
async def set_pxe_settings(payload: dict[str, Any]) -> dict[str, Any]:
    """保存 PXE 配置（ISO 目录、媒体基础 URL）。"""
    if "iso_dir" in payload:
        storage.set_setting(pxe_svc.SET_ISO_DIR, str(payload.get("iso_dir") or ""))
    if "media_base_url" in payload:
        storage.set_setting(pxe_svc.SET_MEDIA_BASE_URL, str(payload.get("media_base_url") or ""))
    return {"ok": True, **(await get_pxe_settings())}


# ------------------------------ 默认凭据配置 ------------------------------

@router.get("/settings/credentials")
async def get_credentials() -> dict[str, Any]:
    """获取各厂商默认带外凭据与 BIOS 密码配置。

    安全考虑：iBMC 密码只返回掩码与「是否已自定义」标记，不回传明文；
    BIOS 密码同样只回传是否已设置。前端保存时提交新值即可。
    """
    creds = credentials.get_vendor_credentials()
    bios = credentials.get_bios_passwords()
    items = []
    for vendor, info in creds.items():
        pw = info.get("password") or ""
        items.append({
            "vendor": vendor,
            "label": info.get("label") or vendor,
            "username": info.get("username") or "",
            "password_mask": _mask(pw),
            "has_password": bool(pw),
            "customized": bool(info.get("customized")),
            "builtin_username": credentials.BUILTIN_CREDS.get(vendor, {}).get("username", ""),
            "bios_password_mask": _mask(bios.get(vendor) or ""),
            "has_bios_password": bool(bios.get(vendor)),
        })
    return {"ok": True, "items": items}


def _mask(secret: str) -> str:
    """密码掩码：保留首尾各 1 位，中间以 * 代替；过短则全掩。"""
    if not secret:
        return ""
    if len(secret) <= 2:
        return "*" * len(secret)
    return f"{secret[0]}{'*' * (len(secret) - 2)}{secret[-1]}"


@router.put("/settings/credentials")
async def set_credentials(payload: dict[str, Any]) -> dict[str, Any]:
    """保存各厂商默认带外凭据与 BIOS 密码。

    payload 形如：
    {
      "credentials": {"inspur": {"username": "admin", "password": "admin"}, ...},
      "bios_passwords": {"huawei": "xxxx", ...}
    }
    password / bios 密码缺省或为 null 表示保持不变；为空字符串表示清除自定义值。
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    creds_in = payload.get("credentials") or {}
    bios_in = payload.get("bios_passwords") or {}
    if not isinstance(creds_in, dict) or not isinstance(bios_in, dict):
        raise HTTPException(status_code=400, detail="credentials / bios_passwords 必须是对象")

    if creds_in:
        credentials.save_vendor_credentials(creds_in)
        # 凭据已变更，必须清空运行期缓存，否则继续用旧密码建连
        credentials.forget()
    if bios_in:
        credentials.save_bios_passwords(bios_in)
    return {"ok": True, **(await get_credentials())}


@router.get("/settings/credentials/resolve")
async def resolve_vendor_credentials() -> dict[str, Any]:
    """供密码列表眼睛切换显示真实带外密码。"""
    items = []
    for vendor, info in credentials.get_vendor_credentials().items():
        items.append({
            "vendor": vendor,
            "label": info.get("label") or vendor,
            "username": info.get("username") or "",
            "password": info.get("password") or "",
            "customized": bool(info.get("customized")),
        })
    return {"ok": True, "items": items}


@router.post("/settings/credentials/reset")
async def reset_credentials(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """恢复出厂默认凭据（清除自定义值）。

    payload 可选 {"vendors": ["inspur"]} 只重置指定厂商；缺省重置全部。
    """
    opts = payload if isinstance(payload, dict) else {}
    vendors = opts.get("vendors")
    targets = [v for v in vendors if isinstance(v, str)] if isinstance(vendors, list) else None

    credentials.reset_vendor_credentials(targets)
    # BIOS 密码同样清除
    bios = credentials.get_bios_passwords()
    bios_targets = targets if targets else list(bios.keys())
    credentials.save_bios_passwords({v: "" for v in bios_targets})
    # 凭据已恢复出厂值，清空运行期缓存
    credentials.forget()

    reset_vendors = targets or list(credentials.BUILTIN_CREDS.keys())
    return {"ok": True, "reset_vendors": reset_vendors, **(await get_credentials())}


@router.post("/settings/credentials/apply-to-bmcs")
async def apply_credentials_to_bmcs(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """把厂商默认凭据回填到已入库但缺少账号的 BMC 记录。

    用于修复此前扫描入库为 generic / 空凭据的记录：按当前识别到的厂商补齐用户名，
    并纠正明显错误的厂商（generic → 实际厂商）。密码不落库，运行时按厂商默认解析。

    payload 可选：
      {"only_missing": true}   仅处理用户名为空的记录（默认）
      {"fix_vendor": true}     允许把 generic 纠正为识别出的厂商（默认）
    """
    opts = payload if isinstance(payload, dict) else {}
    only_missing = opts.get("only_missing", True)
    fix_vendor = opts.get("fix_vendor", True)

    all_creds = credentials.get_vendor_credentials()
    records = storage.list_bmcs()
    updated: list[dict[str, str]] = []
    skipped: list[str] = []

    for rec in records:
        bmc_id = rec["id"]
        vendor = rec.get("vendor") or "generic"
        username = rec.get("username") or ""

        # 厂商纠正：generic 记录尝试用默认凭据登录识别真实厂商
        new_vendor = vendor
        if fix_vendor and vendor in ("", "generic"):
            try:
                pool = credentials.candidate_creds("generic")
                ident = await discovery.identify_vendor_with_creds(
                    rec["host"], 8.0, pool, port=rec.get("port") or 443
                )
            except Exception:
                ident = None
            if ident and ident.get("vendor") not in (None, "generic"):
                new_vendor = ident["vendor"]
                if not username:
                    username = ident.get("username") or ""

        need_username = (not username) if only_missing else True
        vendor_changed = new_vendor != vendor
        if not (need_username or vendor_changed):
            skipped.append(rec["host"])
            continue

        if need_username and not username:
            username = (all_creds.get(new_vendor) or {}).get("username") or ""

        patch: dict[str, Any] = {}
        if vendor_changed:
            patch["vendor"] = new_vendor
        if username and username != (rec.get("username") or ""):
            patch["username"] = username
        if not patch:
            skipped.append(rec["host"])
            continue

        storage.update_bmc(bmc_id, patch)
        updated.append({
            "host": rec["host"],
            "vendor": f"{vendor} → {new_vendor}" if vendor_changed else vendor,
            "username": username,
        })

    return {"ok": True, "updated": updated, "skipped": skipped,
            "updated_count": len(updated), "skipped_count": len(skipped)}


# ------------------------------ 自定义账户（iBMC / 操作系统） ------------------------------

def _account_out(acct: dict[str, Any]) -> dict[str, Any]:
    """账户出参：密码只回掩码与是否已设置，绝不回传明文。"""
    pw = acct.get("password") or ""
    return {
        "id": acct.get("id") or "",
        "username": acct.get("username") or "",
        "password_mask": _mask(pw),
        "has_password": bool(pw),
        "scope": acct.get("scope") or "ibmc",
        "vendor": acct.get("vendor") or "",
        "system_type": acct.get("system_type") or "",
        "distro": acct.get("distro") or "",
        "note": acct.get("note") or "",
    }


def _account_vendors() -> list[dict[str, str]]:
    """账户可绑定的厂商下拉项（与厂商默认凭据页同一份清单）。"""
    return [{"value": k, "label": v} for k, v in credentials.VENDOR_LABELS.items()]


@router.get("/settings/accounts")
async def list_accounts() -> dict[str, Any]:
    """列出自定义账户（iBMC 带外账户 + 操作系统账户）。"""
    items = [_account_out(a) for a in credentials.get_accounts()]
    return {
        "ok": True,
        "items": items,
        "scopes": [
            {"value": "ibmc", "label": "iBMC 带外账户"},
            {"value": "os", "label": "操作系统账户"},
        ],
        "vendors": _account_vendors(),
    }


@router.post("/settings/accounts")
async def create_account(payload: dict[str, Any]) -> dict[str, Any]:
    """新增一个自定义账户。

    payload: {"username","password","scope"("ibmc"|"os"),"vendor","note"}
    用户名与密码必填；scope 缺省为 ibmc（参与 BMC 登录候选）。
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    try:
        credentials.add_account(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 账户会影响 BMC 登录候选，清空运行期缓存，否则继续复用旧凭据
    credentials.forget()
    return {"ok": True, **(await list_accounts())}


@router.put("/settings/accounts/{account_id}")
async def update_account(account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """修改指定账户；password 为 null 表示保持不变。"""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    try:
        credentials.update_account(account_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    credentials.forget()
    return {"ok": True, **(await list_accounts())}


@router.delete("/settings/accounts/{account_id}")
async def delete_account(account_id: str) -> dict[str, Any]:
    """删除指定账户。"""
    credentials.delete_account(account_id)
    credentials.forget()
    return {"ok": True, **(await list_accounts())}


@router.get("/settings/accounts/{account_id}/resolve")
async def resolve_account(account_id: str) -> dict[str, Any]:
    """供主机配置表单回填用户名和密码；密码不写入任务配置。"""
    account = next((item for item in credentials.get_accounts() if item.get("id") == account_id), None)
    if not account:
        raise HTTPException(status_code=404, detail="账户不存在")
    return {
        "ok": True,
        "credential": {
            "id": account["id"],
            "username": account["username"],
            "password": account["password"],
            "scope": account["scope"],
            "system_type": account.get("system_type") or "",
            "distro": account.get("distro") or "",
            "note": account.get("note") or "",
        },
    }


# ------------------------------ 操作系统密码（系统级配置） ------------------------------

@router.get("/settings/os-password")
async def get_os_password() -> dict[str, Any]:
    """读取操作系统（装机 root/管理员）默认密码配置。

    只回掩码与是否已设置，不回传明文；另附生效来源，便于判断页面配置是否真的生效。
    """
    configured = credentials.get_os_password()
    effective = credentials.resolve_os_password()
    if configured:
        source = "credentials"
    elif effective and effective != credentials.DEFAULT_OS_PASSWORD:
        source = "pxe_profile"
    else:
        source = "builtin"
    return {
        "ok": True,
        "password_mask": _mask(configured),
        "has_password": bool(configured),
        "effective_mask": _mask(effective),
        "source": source,
        "default_password": credentials.DEFAULT_OS_PASSWORD,
    }


@router.put("/settings/os-password")
async def set_os_password(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """保存操作系统默认密码。

    payload: {"password": "xxx"}；null 表示保持不变，空串表示清除（回退到兜底值）。
    """
    opts = payload if isinstance(payload, dict) else {}
    if "password" not in opts:
        raise HTTPException(status_code=400, detail="缺少 password 字段")
    credentials.save_os_password(opts.get("password"))
    return {"ok": True, **(await get_os_password())}


# ------------------------------ 界面品牌（logo / 标题） ------------------------------
# 主界面左上角的 logo 图片与文字支持自定义，保存后立即生效（无需重新构建前端）：
#   - 标题存 settings 表；前端启动时拉取并覆盖 preferences.app.name
#   - logo 图片落盘到 BRAND_DIR，由 /api/settings/ui/logo 提供，前端指向该地址
# 图片响应带 no-store，避免浏览器缓存旧图导致"改了看不到"。

_KEY_BRAND = "ui.brand"

# 允许的 logo 图片类型：扩展名 → Content-Type
_BRAND_LOGO_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}

# 落盘文件名固定，便于覆盖与清理（避免每次上传堆积垃圾文件）
_BRAND_LOGO_STEM = "logo"


def _brand_logo_path() -> Path | None:
    """返回当前已落盘的 logo 文件路径；不存在时返回 None。"""
    for suffix in _BRAND_LOGO_TYPES:
        candidate = config.BRAND_DIR / f"{_BRAND_LOGO_STEM}{suffix}"
        if candidate.is_file():
            return candidate
    return None


def _brand_settings() -> dict[str, Any]:
    """读取品牌配置（settings 表，损坏时按空处理）。"""
    raw = storage.get_setting(_KEY_BRAND, "")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def _brand_title() -> str:
    """当前生效的品牌标题（未自定义时用项目默认值）。"""
    saved = _brand_settings()
    return str(saved.get("title") or "").strip() or config.BRAND_DEFAULT_TITLE


@index_router.get("/", response_class=HTMLResponse, include_in_schema=False)
@index_router.get("/index.html", response_class=HTMLResponse, include_in_schema=False)
@index_router.get("/xibmc/{path:path}", response_class=HTMLResponse, include_in_schema=False)
async def serve_spa_index() -> HTMLResponse:
    """SPA 入口：把品牌标题写进 ``<title>`` 与启动遮罩再返回。

    ``dist/index.html`` 里的标题是构建期从 ``VITE_APP_TITLE`` 烤进去的，
    运行期改品牌它不会变——每次刷新都会先看到一遍旧名字（遮罩盖在
    z-index 9999 上，看起来就是"改了不生效"）。这里在服务端替换：
    保存品牌后立即生效，不需要重新构建前端。

    替换失败（产物缺失 / 结构变了）时退回原样返回，至少页面还能打开。
    """
    index = config.WEB_DIST / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404, detail="前端产物缺失")
    try:
        content = index.read_text(encoding="utf-8")
        safe = html_mod.escape(_brand_title(), quote=True)
        content = _HTML_TITLE_RE.sub(
            lambda m: f"{m.group(1)}{safe}{m.group(3)}", content, count=1)
        content = _SPLASH_TITLE_RE.sub(
            lambda m: f"{m.group(1)}{safe}{m.group(3)}", content, count=1)
    except OSError:
        content = index.read_text(encoding="utf-8", errors="replace")
    return HTMLResponse(content, headers={
        "Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"})


@router.get("/settings/ui")
async def get_ui_settings() -> dict[str, Any]:
    """获取界面品牌配置：左上角标题、logo 地址。

    未自定义时返回项目默认值，前端可直接使用，无需再做判空。
    """
    saved = _brand_settings()
    title = str(saved.get("title") or "").strip() or config.BRAND_DEFAULT_TITLE
    name = str(saved.get("name") or "").strip() or config.BRAND_DEFAULT_NAME
    logo_path = _brand_logo_path()
    return {
        "ok": True,
        "title": title,
        "name": name,
        # 有自定义 logo 才给地址；否则前端沿用框架内置 logo
        "logo_url": "/api/settings/ui/logo" if logo_path else "",
        "has_logo": bool(logo_path),
        "default_title": config.BRAND_DEFAULT_TITLE,
        "default_name": config.BRAND_DEFAULT_NAME,
    }


@router.put("/settings/ui")
async def set_ui_settings(payload: dict[str, Any]) -> dict[str, Any]:
    """保存界面品牌配置（标题 / 左上角名称）。

    payload 可含 {"title","name"}；缺省的字段保持不变，空串表示恢复默认。
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    saved = _brand_settings()
    for key in ("title", "name"):
        if key in payload:
            value = str(payload.get(key) or "").strip()
            # 过长直接拒绝：标题会渲染到侧边栏与浏览器标签页
            if len(value) > 60:
                raise HTTPException(status_code=400, detail=f"{key} 长度不能超过 60 个字符")
            if value:
                saved[key] = value
            else:
                saved.pop(key, None)
    storage.set_setting(_KEY_BRAND, json.dumps(saved, ensure_ascii=False))
    return {"ok": True, **(await get_ui_settings())}


@router.post("/settings/ui/logo")
async def upload_ui_logo(file: UploadFile = File(...)) -> dict[str, Any]:
    """上传自定义 logo 图片，替换左上角图标。

    - 仅接受常见图片格式，扩展名白名单校验，防目录穿越
    - 大小受限（默认 2 MB），超限拒绝
    - 固定文件名落盘，重复上传即覆盖，不会堆积旧图
    """
    raw_name = (file.filename or "").strip()
    suffix = Path(raw_name).suffix.lower()
    if suffix not in _BRAND_LOGO_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"仅支持 {', '.join(sorted(_BRAND_LOGO_TYPES))} 格式的图片：{raw_name or '(无文件名)'}",
        )

    max_bytes = config.BRAND_LOGO_MAX_BYTES
    declared = file.size
    if declared and declared > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"logo 过大：{declared / 1024:.0f}KB 超过上限 {max_bytes / 1024:.0f}KB",
        )

    config.BRAND_DIR.mkdir(parents=True, exist_ok=True)
    target = config.BRAND_DIR / f"{_BRAND_LOGO_STEM}{suffix}"

    # 先清掉其它格式的旧 logo，保证 _brand_logo_path() 只命中当前这一张
    for old_suffix in _BRAND_LOGO_TYPES:
        stale = config.BRAND_DIR / f"{_BRAND_LOGO_STEM}{old_suffix}"
        if stale != target and stale.exists():
            stale.unlink()

    written = 0
    try:
        with open(target, "wb") as out:
            while True:
                chunk = await file.read(1024 * 256)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    out.close()
                    target.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413,
                        detail=f"logo 超过上限 {max_bytes / 1024:.0f}KB",
                    )
                out.write(chunk)
    except HTTPException:
        raise
    except Exception as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"logo 写入失败：{exc}") from exc

    if written == 0:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="上传的图片内容为空")

    return {"ok": True, "size": written, **(await get_ui_settings())}


@router.delete("/settings/ui/logo")
async def delete_ui_logo() -> dict[str, Any]:
    """删除自定义 logo，恢复框架内置图标。"""
    for suffix in _BRAND_LOGO_TYPES:
        stale = config.BRAND_DIR / f"{_BRAND_LOGO_STEM}{suffix}"
        if stale.exists():
            stale.unlink(missing_ok=True)
    return {"ok": True, **(await get_ui_settings())}


@router.get("/settings/ui/logo")
async def serve_ui_logo() -> Any:
    """返回自定义 logo 图片。

    带 no-store：logo 文件名固定，若允许缓存，用户换图后浏览器仍显示旧图，
    表现为"上传成功但左上角没变"。
    """
    logo_path = _brand_logo_path()
    if not logo_path:
        raise HTTPException(status_code=404, detail="尚未上传自定义 logo")
    media_type = _BRAND_LOGO_TYPES.get(logo_path.suffix.lower(), "application/octet-stream")
    response = FileResponse(logo_path, media_type=media_type)
    response.headers["Cache-Control"] = "no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response


# ------------------------------ 无人值守安装配置 ------------------------------

@router.get("/unattended/{task_id}")
async def get_unattended_config(task_id: str):
    """获取无人值守安装配置文件。
    
    根据配置类型返回相应的内容类型：
    - autounattend: application/xml
    - kickstart: text/plain
    - preseed: text/plain
    - autoyast: application/xml
    """
    config = unattended.get_unattended_config(task_id)
    if not config:
        raise HTTPException(status_code=404, detail=f"未找到配置: {task_id}")
    
    content_type = config["content_type"]
    content = config["config_content"]
    
    if "xml" in content_type:
        return Response(content=content, media_type=content_type)
    else:
        return PlainTextResponse(content=content)


@router.get("/unattended")
async def list_unattended_configs() -> dict[str, Any]:
    """列出所有无人值守安装配置。"""
    configs = unattended.list_unattended_configs()
    return {
        "count": len(configs),
        "configs": configs,
    }


@router.delete("/unattended/{task_id}")
async def delete_unattended_config(task_id: str) -> dict[str, Any]:
    """删除无人值守安装配置。"""
    deleted = unattended.delete_unattended_config(task_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"未找到配置: {task_id}")
    return {"ok": True, "deleted": task_id}


# ------------------------------ 预启动环境脚本 ------------------------------

@router.post("/preos/raid-scripts")
async def create_raid_script(payload: dict[str, Any]) -> dict[str, Any]:
    """创建 RAID 配置脚本。
    
    Request Body:
        hostname: 服务器主机名
        raid_config: RAID 配置
            - level: RAID 级别 (0, 1, 5, 6, 10, 50, 60)
            - drives: 磁盘列表，如 ["0:0", "0:1", "0:2"]
            - volume_name: 卷名称
            - jbod_mode: 是否先设置为 JBOD 模式
    """
    hostname = payload.get("hostname", "server")
    raid_config = payload.get("raid_config", {})
    
    try:
        result = preos.generate_raid_script(
            hostname=hostname,
            raid_level=raid_config.get("level", "5"),
            drives=raid_config.get("drives", []),
            volume_name=raid_config.get("volume_name", "RAID_Volume"),
            jbod_mode=raid_config.get("jbod_mode", False),
        )
        return {
            "script_id": result["task_id"],
            "script_url": result["script_url"],
            "script_path": result["script_path"],
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"创建 RAID 脚本失败：{exc}") from exc


@router.post("/preos/boot-scripts")
async def create_boot_script(payload: dict[str, Any]) -> dict[str, Any]:
    """创建预启动环境引导脚本。
    
    Request Body:
        hostname: 服务器主机名
        remote_scripts_url: 远程脚本 URL
        network_config: 网络配置
        wait_for_raid_init: 是否等待 RAID 初始化
        set_boot_to_disk: 是否设置下次启动为硬盘
    """
    hostname = payload.get("hostname", "server")
    remote_scripts_url = payload.get("remote_scripts_url", "")
    network_config = payload.get("network_config", {})
    
    try:
        result = preos.generate_preos_boot_script(
            hostname=hostname,
            remote_scripts_url=remote_scripts_url,
            network_dhcp=network_config.get("dhcp", True),
            ip_address=network_config.get("ip", ""),
            subnet_mask=network_config.get("mask", ""),
            gateway=network_config.get("gateway", ""),
            dns_server=network_config.get("dns", ""),
            wait_for_init=payload.get("wait_for_raid_init", False),
            set_boot_to_disk=payload.get("set_boot_to_disk", True),
        )
        return {
            "script_id": result["task_id"],
            "script_url": result["script_url"],
            "script_path": result["script_path"],
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"创建引导脚本失败：{exc}") from exc


@router.post("/preos/pxe-config")
async def create_pxe_config(payload: dict[str, Any]) -> dict[str, Any]:
    """创建 PXE 配置。
    
    Request Body:
        kernel: 内核路径
        initrd: initrd 路径
        append: 内核参数
    """
    try:
        result = preos.generate_pxe_preos_config(
            kernel=payload.get("kernel", "vmlinuz"),
            initrd=payload.get("initrd", "initrd.img"),
            append=payload.get("append", ""),
        )
        return {
            "config_path": result["config_path"],
            "config_content": result["config_content"],
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"创建 PXE 配置失败：{exc}") from exc


@router.post("/unattended/configs")
async def create_unattended_config(payload: dict[str, Any]) -> dict[str, Any]:
    """创建无人值守安装配置。
    
    Request Body:
        os_id: 操作系统 ID
        hostname: 主机名
        admin_password: 管理员密码
        network: 网络配置
        timezone: 时区
    """
    try:
        result = unattended.generate_unattended_config(
            os_id=payload.get("os_id", ""),
            hostname=payload.get("hostname", "server"),
            admin_password=payload.get("admin_password", "Admin@123"),
            network=payload.get("network"),
            partition=payload.get("partition"),
            timezone=payload.get("timezone", "Asia/Shanghai"),
            extra_params=payload.get("extra_params"),
        )
        return {
            "config_id": result["task_id"],
            "config_type": result["config_type"],
            "config_url": result["config_url"],
            "config_path": result["config_path"],
            "boot_parameter": result.get("boot_parameter", ""),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"创建无人值守配置失败：{exc}") from exc


@router.get("/preos/scripts/{task_id}")
async def get_preos_script(task_id: str):
    """获取预启动环境脚本文件。
    
    根据脚本类型返回相应的内容：
    - raid_setup: RAID 配置脚本
    - boot: 引导脚本
    """
    # 尝试获取 RAID 脚本
    script = preos.get_raid_script(task_id)
    if script:
        return PlainTextResponse(content=script["script_content"])
    
    # 尝试获取引导脚本
    script = preos.get_boot_script(task_id)
    if script:
        return PlainTextResponse(content=script["script_content"])
    
    raise HTTPException(status_code=404, detail=f"未找到脚本: {task_id}")


@router.get("/preos/scripts")
async def list_preos_scripts() -> dict[str, Any]:
    """列出所有预启动环境脚本。"""
    scripts = preos.list_scripts()
    return {
        "count": len(scripts),
        "scripts": scripts,
    }


@router.delete("/preos/scripts/{task_id}")
async def delete_preos_script(task_id: str) -> dict[str, Any]:
    """删除预启动环境脚本。"""
    deleted = preos.delete_script(task_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"未找到脚本: {task_id}")
    return {"ok": True, "deleted": task_id}


