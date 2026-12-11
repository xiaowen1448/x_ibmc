"""操作系统自动安装（无人值守）：按 OS 家族配置应答脚本 + 菜单↔ISO 对应核查。

三个接口群：

1. ``/pxe-local/auto-install/overview``——按 ``os_type`` 的家族总览：
   每个家族当前有哪些就绪 ISO / 哪些版本、菜单会用它家的哪个无人值守脚本、
   脚本在不在、绑定的装机方案是谁。这是「各系统无人值守脚本配置」的数据源。
2. ``/pxe-local/unattended-scripts``——脚本库 CRUD（列表带"被哪些家族引用"）。
3. ``/pxe-local/menu-iso-map``——引导菜单条目 ↔ ISO 目录的双向对应核查：
   条目引用的 ISO 消失了（孤儿条目）、就绪 ISO 没有条目（漏配）都会点名。

与 netboot.xyz 的对应关系：netboot.xyz 按发行版/版本组织安装条目，
每个条目可挂一个自动安装脚本；这里按 ``os_type`` 家族组织（同一家族的
多个版本共用一套脚本命名规则），条目与 ISO 一一对应，脚本按家族+版本
自动猜中。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException

from ... import storage
from ...pxe_local import image_versions, install_plans, iso_catalog
from ...pxe_local import menu as menu_mod
from ...pxe_local import menu_template
from ...pxe_local import service as pxe_service
from ...pxe_local.service import manager

router = APIRouter()

# 无人值守脚本的家族候选表（与 menu._guess_unattended 的 prefer 同源）；
# 用来把库里的文件归类到家族，以及给"缺脚本"的家族提示该建什么名字。
_FAMILY_SCRIPT_NAMES: dict[str, tuple[str, ...]] = {
    "ubuntu": ("user-data", "ubuntu-24.04-user-data"),
    "ubuntu-desktop": ("ubuntu-desktop-user-data",),
    "centos": ("centos.ks",),
    "rocky": ("rocky.ks",),
    "alma": ("alma.ks",),
    "openeuler": ("openeuler.ks",),
    "kylin": ("kylin.ks",),
    "fedora": ("fedora.ks",),
    "opensuse": ("autoyast.xml",),
    "sles": ("autoyast.xml",),
    "debian": ("preseed.cfg",),
    "esxi": ("ks.cfg", "esxi.ks"),
    "windows": ("autounattend.xml", "windows-autounattend.xml"),
    "windows-server": ("windows-autounattend.xml", "autounattend.xml"),
}

#: 家族 → 人类可读名（前端列表用）
_FAMILY_LABELS: dict[str, str] = {
    "ubuntu": "Ubuntu Server",
    "ubuntu-desktop": "Ubuntu Desktop",
    "centos": "CentOS",
    "rocky": "Rocky Linux",
    "alma": "AlmaLinux",
    "openeuler": "openEuler",
    "kylin": "Kylin",
    "fedora": "Fedora",
    "opensuse": "openSUSE",
    "sles": "SLES",
    "debian": "Debian",
    "esxi": "VMware ESXi",
    "windows": "Windows",
    "windows-server": "Windows Server",
    "generic": "工具盘 / 其它",
}


def _unattended_root() -> Path:
    return pxe_service.UNATTENDED_ROOT


def _script_files() -> list[dict[str, Any]]:
    """无人值守目录里的文件清单（不含子目录）。"""
    root = _unattended_root()
    if not root.is_dir():
        return []
    out = []
    for p in sorted(root.iterdir()):
        if not p.is_file():
            continue
        st = p.stat()
        out.append({"name": p.name, "size": st.st_size,
                    "modified": int(st.st_mtime)})
    return out


def _script_names() -> list[str]:
    return [f["name"] for f in _script_files()]


def _family_usage() -> dict[str, list[str]]:
    """{脚本文件名: [引用它的家族]}——按 catalog 里就绪 ISO 的家族+版本实猜。"""
    catalog = iso_catalog.ISOCatalog()
    usage: dict[str, list[str]] = {}
    seen: set[tuple[str, str]] = set()
    names = _script_names()
    for rec in catalog.ready_isos():
        family = (rec.os_family or "").strip()
        version = str(rec.version or "").strip()
        if not family or (family, version) in seen:
            continue
        seen.add((family, version))
        os_key = image_versions.image_key(family, version)
        picked = menu_mod._guess_unattended(os_key, names)
        if picked:
            usage.setdefault(picked, [])
            if family not in usage[picked]:
                usage[picked].append(family)
    return usage


def _family_plan(family: str, version: str = "") -> Optional[dict[str, Any]]:
    """家族当前解析到的装机方案（配置页维护，按 os_type+version）。"""
    try:
        os_key = image_versions.image_key(family, version)
        os_type = image_versions.os_type_of(os_key) or family
        plan = install_plans.effective(os_type, version)
        return plan if plan and plan.get("id") else None
    except Exception:  # noqa: BLE001 - 方案解析失败不该让总览 500
        return None


def _kernel_preview(family: str, version: str, answer_file: str) -> str:
    """该家族条目会拿到的内核参数摘要（与菜单渲染同源）。"""
    catalog = iso_catalog.ISOCatalog()
    rec = next((r for r in catalog.ready_isos()
                if (r.os_family or "").strip() == family
                and str(r.version or "").strip() == version), None)
    if rec is None:
        return ""
    os_key = image_versions.image_key(family, version)
    base = "http://<控制台>:8787"
    ua = f"{base}/pxe/unattended"
    ks = f"{ua}/{answer_file}" if answer_file else ""
    fam = family.lower()
    if fam.startswith("ubuntu"):
        # netboot.xyz 形态：kernel/initrd 走 eiso，squashfs 用 url= 整块进
        # tmpfs（stock iPXE 即可，不需要改版 ROM 的 HTTP 块设备）
        return (f"kernel … root=/dev/ram0 ramdisk_size=<按 ISO 大小> "
                f"url=<riso> ip=dhcp autoinstall cloud-config-url=/dev/null"
                + (f" ds=nocloud-net;s={ks}/" if ks else "")
                + "  （需客户端内存 ≥ ISO 大小 + 2GB）")
    if fam in ("centos", "rocky", "alma", "openeuler", "kylin", "fedora",
               "centos-desktop", "rocky-desktop", "alma-desktop"):
        return ("kernel … ip=dhcp inst.repo=<eiso 根>/"
                + (f" inst.ks={ks} inst.ks.sendmac inst.ks.sendsn" if ks else ""))
    if fam == "esxi":
        return f"chain <eiso>/efi/boot/bootx64.efi -c <esxi-boot.cfg>" + (
            f"（ks={ks}）" if ks else "")
    if fam.startswith("windows"):
        return "wimboot 五件套（取自 eiso）" + (
            f" + autounattend.xml（{ks}）" if ks else "")
    if fam == "debian":
        return "kernel … ip=dhcp" + (f" auto url={ks}" if ks else "")
    if fam in ("opensuse", "sles"):
        return "kernel … ip=dhcp" + (f" autoyast={ks}" if ks else "")
    return "sanboot <riso>（工具盘整块直启）"


# ============================ 家族总览 ============================

@router.get("/pxe-local/auto-install/overview")
async def auto_install_overview() -> dict[str, Any]:
    """按 os_type 家族总览：就绪 ISO、将使用的无人值守脚本、绑定的方案。"""
    catalog = iso_catalog.ISOCatalog()
    names = _script_names()
    groups: dict[str, dict[str, Any]] = {}
    for rec in catalog.ready_isos():
        family = (rec.os_family or "").strip() or "generic"
        version = str(rec.version or "").strip()
        g = groups.setdefault(family, {
            "family": family,
            "label": _FAMILY_LABELS.get(family, family),
            "versions": [],
            "iso_count": 0,
            "isos": [],
        })
        g["iso_count"] += 1
        if version and version not in g["versions"]:
            g["versions"].append(version)
        g["isos"].append({"id": rec.id, "filename": rec.filename,
                          "version": version, "display_name": rec.display_name})

    usage = _family_usage()
    out = []
    for family, g in sorted(groups.items(), key=lambda kv: kv[1]["label"]):
        # 该家族（按版本逐个）会用的脚本：任一带版本的 ISO 猜中即算
        used: list[str] = []
        for version in (g["versions"] or [""]):
            os_key = image_versions.image_key(family, version)
            picked = menu_mod._guess_unattended(os_key, names)
            if picked and picked not in used:
                used.append(picked)
        plan = _family_plan(family, g["versions"][0] if g["versions"] else "")
        g["answer_files"] = used
        g["answer_ready"] = bool(used)
        g["plan"] = ({"id": plan["id"], "name": plan.get("name", "")}
                     if plan else None)
        g["kernel_preview"] = _kernel_preview(
            family, g["versions"][0] if g["versions"] else "", used[0] if used else "")
        g["expected_names"] = list(_FAMILY_SCRIPT_NAMES.get(family, ()))
        out.append(g)
    from ...pxe_local import service as pxe_local
    cfg = pxe_local.get_config()
    return {"ok": True, "count": len(out), "families": out,
            "menu_style": cfg.get("menu_style", "netbootxyz"),
            "upstream_menu_url": cfg.get("upstream_menu_url", "")}


# ============================ 脚本库 ============================

@router.get("/pxe-local/unattended-scripts")
async def list_unattended_scripts() -> dict[str, Any]:
    """脚本库列表（带"被哪些家族引用"）。"""
    usage = _family_usage()
    items = []
    for f in _script_files():
        used_by = usage.get(f["name"], [])
        items.append({**f, "used_by": used_by,
                      "used": bool(used_by)})
    return {"ok": True, "count": len(items), "items": items,
            "root": str(_unattended_root())}


@router.post("/pxe-local/unattended-scripts")
async def create_unattended_script(payload: dict[str, Any]) -> dict[str, Any]:
    """新建无人值守脚本（重名/非法名拒绝，不静默覆盖）。"""
    name = str((payload or {}).get("name") or "").strip().strip("/")
    if not name or name.startswith("."):
        raise HTTPException(status_code=400, detail="文件名不合法")
    if "/" in name or "\\" in name:
        raise HTTPException(status_code=400, detail="文件名不能带路径")
    root = _unattended_root()
    target = menu_mod.safe_subpath(root, name)
    if target is None:
        raise HTTPException(status_code=400, detail="文件名不合法")
    if target.exists():
        raise HTTPException(status_code=409, detail=f"{name} 已存在")
    root.mkdir(parents=True, exist_ok=True)
    target.write_text(str((payload or {}).get("content") or ""), encoding="utf-8")
    return {"ok": True, "name": target.name,
            "size": target.stat().st_size,
            "message": f"已创建 {target.name}"}


@router.delete("/pxe-local/unattended-scripts/{name}")
async def delete_unattended_script(name: str) -> dict[str, Any]:
    """删除无人值守脚本（被菜单条目引用的会给警告头，不阻断）。"""
    raw = str(name or "").strip().strip("/")
    if not raw or "/" in raw or "\\" in raw or raw.startswith("."):
        raise HTTPException(status_code=400, detail="文件名不合法")
    root = _unattended_root()
    target = menu_mod.safe_subpath(root, raw)
    if target is None or not target.is_file():
        raise HTTPException(status_code=404, detail=f"脚本不存在：{raw}")
    engine = menu_template.MenuTemplateEngine()
    referencing = []
    for tpl in engine.list_templates():
        for e in (tpl.get("entries") or []):
            if str(e.get("answer_file") or "").strip() == target.name:
                referencing.append(tpl.get("name") or f"template-{tpl.get('id')}")
                break
    target.unlink()
    return {"ok": True, "deleted": target.name,
            "referenced_by": referencing,
            "message": (f"已删除 {target.name}；仍被菜单 {', '.join(referencing)} 引用，"
                        "相关条目会退回落家族自动猜测"
                        if referencing else f"已删除 {target.name}")}


# ============================ 菜单 ↔ ISO 对应核查 ============================

@router.get("/pxe-local/menu-iso-map")
async def menu_iso_map() -> dict[str, Any]:
    """引导菜单条目 ↔ ISO 目录的双向对应核查。

    返回每条 install 条目的 ISO 寻址结果（目录记录在不在、文件在不在、
    应答文件在不在），以及两类孤儿：
    - ``orphan_entries``：条目绑的 ISO 没了（删了 ISO 没同步菜单）
    - ``uncovered_isos``：就绪 ISO 没有对应条目（导了新 ISO 没同步菜单）
    """
    catalog = iso_catalog.ISOCatalog()
    records = {r.id: r for r in catalog.list_isos()}
    ready = {r.id for r in catalog.ready_isos()}
    script_names = set(_script_names())

    engine = menu_template.MenuTemplateEngine()
    tpls = engine.list_templates()
    default_tpl = next((t for t in tpls if t.get("is_default")), None)
    source = "template" if default_tpl else "classic"

    entries: list[dict[str, Any]] = []
    orphan_entries: list[dict[str, Any]] = []
    covered: set[int] = set()

    def _check(ident: str, label: str, iso_id: Any, answer_file: str) -> None:
        row: dict[str, Any] = {"ident": ident, "label": label,
                               "iso_id": iso_id, "answer_file": answer_file}
        if not iso_id:
            row["status"] = "builtin"
            entries.append(row)
            return
        try:
            iso_id_int = int(iso_id)
        except (TypeError, ValueError):
            row["status"] = "bad-iso-id"
            orphan_entries.append(row)
            entries.append(row)
            return
        rec = records.get(iso_id_int)
        if rec is None:
            row["status"] = "iso-missing"
            row["detail"] = f"目录里没有 id={iso_id_int} 的 ISO"
            orphan_entries.append(row)
            entries.append(row)
            return
        covered.add(iso_id_int)
        row["filename"] = rec.filename
        row["os_family"] = rec.os_family
        row["version"] = rec.version
        if iso_id_int not in ready:
            row["status"] = "iso-not-ready"
            row["detail"] = f"ISO 状态 {rec.status}"
            entries.append(row)
            return
        from ...pxe_local import eiso as eiso_mod
        disk_file = eiso_mod.iso_dir() / rec.filename
        if not disk_file.is_file():
            row["status"] = "file-missing"
            row["detail"] = f"{disk_file} 不在磁盘上（陈尸记录）"
            orphan_entries.append(row)
            entries.append(row)
            return
        if answer_file and answer_file not in script_names:
            row["status"] = "answer-missing"
            row["detail"] = f"无人值守脚本 {answer_file} 不存在"
            entries.append(row)
            return
        row["status"] = "ok"
        entries.append(row)

    if default_tpl:
        for e in (default_tpl.get("entries") or []):
            if e.get("builtin"):
                continue
            _check(str(e.get("ident") or ""), str(e.get("label") or ""),
                   e.get("iso_id"), str(e.get("answer_file") or "").strip())
    else:
        # 经典链路：菜单由 ISO 目录实时生成，逐条记录即条目
        for rec in catalog.ready_isos():
            _check(f"install-{rec.id}", rec.display_name or rec.filename,
                   rec.id, "")

    uncovered = [{"id": r.id, "filename": r.filename,
                  "os_family": r.os_family, "version": r.version}
                 for r in catalog.ready_isos() if r.id not in covered]

    ok_count = sum(1 for e in entries if e["status"] == "ok")
    return {
        "ok": True,
        "source": source,
        "template_id": (default_tpl or {}).get("id"),
        "template_name": (default_tpl or {}).get("name", ""),
        "summary": {
            "ready_isos": len(ready),
            "menu_entries": len([e for e in entries if e["status"] != "builtin"]),
            "matched": ok_count,
            "orphan_entries": len(orphan_entries),
            "uncovered_isos": len(uncovered),
            "healthy": not orphan_entries and not uncovered,
        },
        "entries": entries,
        "orphan_entries": orphan_entries,
        "uncovered_isos": uncovered,
    }
