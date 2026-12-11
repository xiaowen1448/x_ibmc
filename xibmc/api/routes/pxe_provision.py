"""PXE 批量装机的 REST 接口：机器档案 + 安装源文件上传。

对应实施方案 Phase A。与 ``local_pxe.py``（PXE 服务本身的管理接口）分工：

- 本模块管"**装哪些机器、每台机器长什么样**"（档案库 / Excel 导入导出 / BMC 关联）
  以及"**往安装源目录里放文件**"（ISO 解压树、无人值守文件、RAID CLI 工具包）；
- 客户端实际来取的应答文件（``/pxe/ks`` 等）在 Phase B 挂到 ``local_pxe.serve_router``，
  因为它们和 iPXE 菜单一样属于"PXE 客户端可见"的根路径接口。
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response

from ... import pxe_local, storage
from ...pxe_local import machines as machines_mod

router = APIRouter()

# 上传分块大小：1 MiB
_CHUNK = 1024 * 1024

# 角色 → (目录, 单文件大小上限)。soft 放 RAID CLI 工具包（arcconf/storcli/perccli...），
# 由 kickstart 的 %pre 经 http://<本机>/pxe/soft/ 下载。
_UPLOAD_ROLES: dict[str, tuple[Any, int]] = {
    "images": (lambda: pxe_local.IMAGES_ROOT, 8 * 1024 ** 3),
    "unattended": (lambda: pxe_local.UNATTENDED_ROOT, 32 * 1024 ** 2),
    "soft": (lambda: pxe_local.IMAGES_ROOT / "soft", 512 * 1024 ** 2),
}


def _registry() -> machines_mod.MachineRegistry:
    return machines_mod.registry()


# ============================ 机器档案 ============================

@router.get("/pxe-local/sns")
async def list_machine_serials() -> dict[str, Any]:
    """全部序列号清单（对齐 Installer ``GET /sns`` / ``GetAllSN``）。

    给 CMDB / 巡检脚本做交叉核对用：只有序列号，不带任何业务字段。
    """
    from ...pxe_local import machines as machines_mod
    rows = machines_mod.registry().list()
    return {"ok": True, "count": len(rows),
            "serials": [str(r.get("serial_number") or "") for r in rows if r]}


@router.get("/pxe-local/machines/column-names")
async def list_machine_column_names() -> dict[str, Any]:
    """机器档案的列名（对齐 Installer ``GET /machines?list=ColumnNames``）。

    上游查 information_schema；我们直接给 ``machines.COLUMNS`` 这一份
    唯一真相，附带中文表头、英文表头与是否必填，方便外部按名字取字段。
    """
    from ...pxe_local import machines as machines_mod
    columns = [{"field": field, "label_cn": cn, "label_en": en, "required": req}
               for field, cn, en, req in machines_mod.COLUMNS]
    return {"ok": True, "count": len(columns), "columns": columns,
            "aliases": machines_mod.HEADER_ALIASES}


@router.get("/pxe-local/machines/summary")
async def machines_summary() -> dict[str, Any]:
    """按装机状态分组的机器计数（装机看板用）。"""
    return {"ok": True, "counts": _registry().counts()}


@router.get("/pxe-local/machines/template.xlsx")
async def machines_template() -> Response:
    """下载机器档案 Excel 模板（含表头与一行示例）。"""
    data = _registry().export_template()
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=pxe_machines_template.xlsx"},
    )


@router.get("/pxe-local/machines/export.xlsx")
async def machines_export() -> Response:
    """导出当前机器档案为 Excel。"""
    data = _registry().export_rows()
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=pxe_machines.xlsx"},
    )


@router.post("/pxe-local/machines/import")
async def machines_import(file: UploadFile = File(...)) -> dict[str, Any]:
    """导入机器档案（Excel / CSV）。

    - 逐行校验，坏行跳过并在 ``skipped`` 里给出原因，不影响其它行；
    - 序列号已存在 → 更新；不存在 → 新增；
    - 返回 ``{"total", "imported", "updated", "skipped"}``。
    """
    name = (file.filename or "").lower()
    raw = await file.read()
    await file.close()
    if not raw:
        raise HTTPException(status_code=400, detail="文件为空")
    try:
        if name.endswith(".xlsx") or name.endswith(".xlsm"):
            result = _registry().import_xlsx(raw)
        elif name.endswith(".csv") or name.endswith(".txt"):
            result = _registry().import_csv(raw.decode("utf-8-sig", errors="replace"))
        else:
            raise HTTPException(status_code=400,
                                detail="仅支持 .xlsx / .csv（Excel 请另存为 xlsx）")
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 解析失败统一转 400，带上原因
        raise HTTPException(status_code=400, detail=f"解析失败: {exc}") from exc
    return {"ok": not result["skipped"], **result}


@router.post("/pxe-local/machines/sync-from-bmc")
async def machines_sync_from_bmc(payload: dict[str, Any]) -> dict[str, Any]:
    """从 BMC 采集库存，回填机器档案（机型 / 序列号 / 网卡 MAC）。

    Request Body:
        bmc_id: BMC 资产 id（必填）
        serial: 档案序列号（可选；缺省用 BMC 采到的序列号）
    只回填空缺字段，不覆盖人工填写值。
    """
    from ._common import open_adapter, require_bmc
    bmc_id = str((payload or {}).get("bmc_id") or "").strip()
    if not bmc_id:
        raise HTTPException(status_code=400, detail="必须提供 bmc_id")
    rec = require_bmc(bmc_id)
    adapter = await open_adapter(rec)
    try:
        info = await adapter.get_info()
        inventory = await adapter.get_inventory()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"采集失败: {exc}") from exc
    finally:
        await adapter.close()

    serial = str((payload or {}).get("serial") or "").strip() or str(
        (info or {}).get("serial_number") or "")
    if not serial:
        raise HTTPException(status_code=400, detail="未能取到序列号，请显式提供 serial")
    data = dict(inventory or {})
    data.setdefault("model", (info or {}).get("model") or "")
    row = _registry().update_from_inventory(serial, data)
    if row is None:
        raise HTTPException(status_code=404,
                            detail=f"档案中无序列号 {serial}，请先在档案里登记")
    return {"ok": True, "serial": serial, "machine": row}


@router.get("/pxe-local/machines")
async def list_machines(status: str = "") -> dict[str, Any]:
    """机器档案列表；status 可按装机状态过滤。"""
    items = _registry().list(status)
    return {"ok": True, "count": len(items), "items": items,
            "counts": _registry().counts()}


@router.post("/pxe-local/machines")
async def create_machine(payload: dict[str, Any]) -> dict[str, Any]:
    """新增一台机器档案（serial_number 必填）。"""
    serial = str((payload or {}).get("serial_number") or "").strip()
    if not serial:
        raise HTTPException(status_code=400, detail="必须提供 serial_number")
    if storage.get_pxe_machine(serial) is not None:
        raise HTTPException(status_code=409, detail=f"序列号已存在: {serial}")
    row = _registry().upsert(serial, payload)
    return {"ok": True, **row}


@router.get("/pxe-local/machines/{serial}")
async def get_machine(serial: str) -> dict[str, Any]:
    """单台机器档案详情。"""
    row = _registry().get(serial)
    if row is None:
        raise HTTPException(status_code=404, detail="机器档案不存在")
    return {"ok": True, **row}


@router.put("/pxe-local/machines/{serial}")
async def update_machine(serial: str, payload: dict[str, Any]) -> dict[str, Any]:
    """局部更新机器档案（分组、网络、RAID、OS、状态等）。"""
    if storage.get_pxe_machine(serial) is None:
        raise HTTPException(status_code=404, detail="机器档案不存在")
    try:
        row = _registry().upsert(serial, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **row}


@router.delete("/pxe-local/machines/{serial}")
async def delete_machine(serial: str) -> dict[str, Any]:
    """删除机器档案（不影响已在跑的装机任务）。"""
    if not _registry().delete(serial):
        raise HTTPException(status_code=404, detail="机器档案不存在")
    return {"ok": True, "deleted": serial}


@router.post("/pxe-local/machines/{serial}/bind-bmc")
async def bind_machine_bmc(serial: str, payload: dict[str, Any]) -> dict[str, Any]:
    """把档案关联到 BMC 资产（批量装机的带外操作依据）。"""
    bmc_id = str((payload or {}).get("bmc_id") or "").strip()
    if not bmc_id:
        raise HTTPException(status_code=400, detail="必须提供 bmc_id")
    try:
        row = _registry().bind_bmc(serial, bmc_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail="机器档案不存在")
    return {"ok": True, **row}


# ============================ 装机方案（RAID / 网络 / 默认值） ============================

@router.get("/pxe-local/provision/defaults")
async def read_provision_defaults() -> dict[str, Any]:
    """全局装机默认值（root 密码、时区、DNS、分区、额外参数）。

    密码只回 ``has_admin_password``，不明文返回。
    """
    from ...pxe_local import profiles
    return {"ok": True, "defaults": profiles.public_defaults()}


@router.put("/pxe-local/provision/defaults")
async def write_provision_defaults(payload: dict[str, Any]) -> dict[str, Any]:
    """保存全局装机默认值。密码留空表示不修改原密码。

    除原有字段外接受 ``partition_plan``（结构化分区表，见 xibmc/partition.py）
    与 ``username``（除 root 外额外创建的普通用户）。
    """
    from ...pxe_local import profiles
    data = dict(payload or {})
    if "admin_password" in data and not str(data.get("admin_password") or "").strip():
        data.pop("admin_password")
    # 分区方案先校验，非法配置不进库（避免现场装到一半才报错）
    if "partition_plan" in data and data["partition_plan"] is not None:
        from ... import partition as partition_mod
        errors = partition_mod.validate(data["partition_plan"])
        if errors:
            raise HTTPException(status_code=400, detail="分区定义不合法：" + "；".join(errors))
    return {"ok": True, "defaults": profiles.save_defaults(data)}


def _render_install_script(payload: dict[str, Any]) -> dict[str, Any]:
    """按所选镜像 + 分区定义 + 用户密码渲染自动化安装脚本（不落盘）。

    抽出来给「全局默认值」和「装机方案」两条入口共用：
    - payload 里带 ``plan_id`` 时，分区 / 密码 / 用户 / 时区 / DNS 取自该方案；
    - 否则用全局默认值（``pxe_provision.*``）。
    """
    from ...pxe_local import install_plans, profiles
    from ...pxe_local.iso_catalog import ISOCatalog

    data = dict(payload or {})
    catalog = ISOCatalog()

    os_id = str(data.get("os_id") or "").strip()
    iso_id = data.get("iso_id")
    rec = None
    if iso_id:
        rec = catalog.get(int(iso_id))
        if rec is None:
            raise HTTPException(status_code=404, detail=f"ISO 不存在：{iso_id}")
        os_id = os_id or profiles.resolve_os_id(rec.id) or profiles.resolve_os_id(rec.os_family)

    plan_id = data.get("plan_id")
    cfg = profiles.defaults()
    if plan_id:
        plan = install_plans.get_plan(int(plan_id))
        if plan is None:
            raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
        cfg = install_plans.effective(plan.get("os_type", ""), plan.get("version", ""))
        # fall back to the plan's own target image when the caller gave neither
        if not os_id and not iso_id:
            os_id = str(
                plan.get("script_os_id")
                or (f"{plan.get('os_type')}-{plan['version']}" if plan.get("version") else "")
                or plan.get("os_type")
                or ""
            )

    # 允许直接给发行派名（ubuntu / centos）：解析成 catalog id
    if os_id and not catalog_has_os(os_id):
        os_id = profiles.resolve_os_id(os_id) or os_id

    if not os_id:
        raise HTTPException(
            status_code=400,
            detail="无法确定操作系统：请传 iso_id 或可识别的 os_id")

    hostname = str(data.get("hostname") or "").strip() or f"host-{iso_id or os_id}"
    password = str(data.get("admin_password") or "") or cfg["admin_password"]
    username = str(data.get("username") or cfg.get("username") or "")
    partition = data.get("partition_plan") or data.get("partition") or cfg.get("partition_plan") or {"method": "automatic"}
    timezone = str(data.get("timezone") or cfg["timezone"])
    network = data.get("network") or {"dhcp": True}

    from ... import partition as partition_mod
    errors = partition_mod.validate(partition)
    if errors:
        raise HTTPException(status_code=400, detail="分区定义不合法：" + "；".join(errors))

    from ... import unattended
    # 控制台对外基址：装机完成回呼（late-commands）要指到客户端可达的地址，
    # 用 127.0.0.1 会让回呼永远失败
    base_url = pxe_local.get_config().get("media_base_url", "")
    result = unattended.generate_unattended_config(
        os_id=os_id,
        hostname=hostname,
        admin_password=password,
        network=network,
        partition=partition,
        timezone=timezone,
        extra_params=cfg.get("extra_params") or {},
        persist=False,
        username=username,
        base_url=base_url,
    )
    image_key = (rec.image_key if rec is not None else "")
    filename = _answer_filename(result["config_type"], os_id, image_key)
    return {
        "ok": True,
        "os_id": os_id,
        "iso_id": int(iso_id) if iso_id else None,
        "image_key": image_key,
        "config_type": result["config_type"],
        "filename": filename,
        "content": result["config_content"],
        "boot_parameter": result.get("boot_parameter", ""),
        "warnings": _script_warnings(result["config_content"], result["config_type"]),
    }


@router.post("/pxe-local/install-script/preview")
async def preview_install_script(payload: dict[str, Any]) -> dict[str, Any]:
    """按所选镜像 + 分区定义 + 用户密码渲染自动化安装脚本（不落盘）。

    Request Body:
        plan_id: 装机方案 id（可选）；带了就按方案取分区/密码/用户/时区/DNS
        iso_id: ISO 目录条目 id（优先）；或 os_id 直接给 catalog 的 OS id
        hostname: 主机名（默认 host-<iso_id>）
        network: {dhcp: bool, ip, mask, gateway, dns}
        partition_plan / partition: 分区定义（结构化表或 automatic/custom）
        admin_password: root 密码；留空则用方案值或全局默认值
        username: 额外创建的普通用户
        timezone: 时区

    返回脚本内容、格式类型、建议文件名与引导参数，供前端预览 / 下载。
    """
    return _render_install_script(payload)


@router.post("/pxe-local/install-script/save")
async def save_install_script(payload: dict[str, Any]) -> dict[str, Any]:
    """渲染自动化安装脚本并写入 ``data/pxe/unattended/``，让引导菜单直接引用。

    命名按镜像版本区分（``ubuntu-24.04-user-data`` / ``centos-7.9.ks``），
    这样多版本镜像可以各自挂各自的应答文件，互不覆盖；
    ``menu._guess_unattended`` 已支持这种版本化命名。
    """
    from ...pxe_local import profiles
    from ...pxe_local.iso_catalog import ISOCatalog
    from ...pxe_local.service import UNATTENDED_ROOT

    preview = await preview_install_script(payload)
    filename = preview["filename"]
    UNATTENDED_ROOT.mkdir(parents=True, exist_ok=True)
    target = UNATTENDED_ROOT / filename
    target.write_text(preview["content"], encoding="utf-8")

    cfg = pxe_local.get_config()
    url = f"{cfg['media_base_url'].rstrip('/')}/pxe/unattended/{filename}"
    return {
        "ok": True,
        "filename": filename,
        "path": str(target),
        "url": url,
        "config_type": preview["config_type"],
        "os_id": preview["os_id"],
        "image_key": preview["image_key"],
        "content": preview["content"],
        "warnings": preview["warnings"],
        "message": f"已写入 {target}，引导菜单会在下次 PXE 启动时引用它",
    }


def catalog_has_os(os_id: str) -> bool:
    """os_id 是否已经是 catalog 里的规范 id（ubuntu-24.04 / centos-7.9 ...）。"""
    from ...catalog.os_images import get_os
    return bool(get_os(os_id))


def _answer_filename(config_type: str, os_id: str, image_key: str) -> str:
    """应答文件的规范名：带镜像版本前缀，避免多版本互相覆盖。"""
    suffix = {
        "kickstart": "ks",
        "preseed": "preseed.cfg",
        "autoinstall": "user-data",
        "autounattend": "autounattend.xml",
        "autoyast": "autoinst.xml",
    }.get(config_type, "ks")
    stem = image_key or os_id or "host"
    stem = stem.replace("/", "-")
    return f"{stem}-{suffix}"


def _script_warnings(content: str, config_type: str) -> list[str]:
    """生成脚本里的可疑点（如 Windows 明文密码），回给前端提示。"""
    warnings: list[str] = []
    if config_type == "autounattend" and "<PlainText>true</PlainText>" in content:
        warnings.append("Windows AutoUnattend 的 Administrator 密码以明文存放，"
                        "请把 data/pxe/unattended 目录的访问权限限制给运维")
    if config_type == "autoyast" and "<encrypted config:type=\"boolean\">false" in content:
        warnings.append("AutoYaST 的 root 密码以明文存放，请限制 unattended 目录访问权限")
    if "inst.stage2" in content and "inst.repo" not in content:
        warnings.append("使用 inst.stage2 指向解压目录：该目录不含 Packages/repodata，"
                        "anaconda 可能找不到安装源，建议改用整块 ISO 的 inst.repo")
    return warnings


@router.post("/pxe-local/raid/validate")
async def validate_raid_plan(payload: dict[str, Any]) -> dict[str, Any]:
    """校验一份 RAID 方案（不落库），返回错误列表与规格摘要。"""
    from ...pxe_local import raid
    plan = raid.RaidPlan.from_dict(payload)
    errors = plan.validate()
    return {"ok": not errors, "errors": errors, "summary": plan.summary()}


@router.post("/pxe-local/raid/preview")
async def preview_raid_pre_script(payload: dict[str, Any]) -> dict[str, Any]:
    """预览 RAID 方案生成的 kickstart %pre 片段（供前端对照）。"""
    from ...pxe_local import raid
    plan = raid.RaidPlan.from_dict(payload)
    base = str((payload or {}).get("soft_base_url") or "")
    return {"ok": True, "pre_script": raid.render_pre_script(plan, soft_base_url=base),
            "errors": plan.validate()}


@router.post("/pxe-local/bmc-network/validate")
async def validate_bmc_network(payload: dict[str, Any]) -> dict[str, Any]:
    """校验一份带外网络方案（不落库）。"""
    from ...pxe_local import bmcnet
    plan = bmcnet.BmcNetworkPlan.from_dict(payload)
    errors = plan.validate()
    return {"ok": not errors, "errors": errors, "summary": plan.summary()}


@router.post("/pxe-local/bmc-network/preview")
async def preview_bmc_network(payload: dict[str, Any]) -> dict[str, Any]:
    """预览带外网络方案生成的 kickstart %pre 片段（供前端对照）。

    也可以直接传 ``serial``：按机器档案渲染，便于在装机前确认这台机器
    到底会往 BMC 写什么。
    """
    from ...pxe_local import bmcnet
    from ...pxe_local import machines as machines_mod

    serial = str((payload or {}).get("serial") or "").strip()
    if serial:
        row = machines_mod.registry().get(serial)
        if row is None:
            raise HTTPException(status_code=404, detail="机器档案不存在")
        plan = bmcnet.BmcNetworkPlan.from_machine(row)
    else:
        plan = bmcnet.BmcNetworkPlan.from_dict(payload)

    base = str((payload or {}).get("soft_base_url") or "")
    family = str((payload or {}).get("os_family") or "")
    return {"ok": not plan.validate(), "errors": plan.validate(),
            "summary": plan.summary(),
            "pre_script": bmcnet.render_pre_script(plan, soft_base_url=base,
                                                   os_family=family)}


@router.post("/pxe-local/machines/batch-update")
async def batch_update_machines(payload: dict[str, Any]) -> dict[str, Any]:
    """把一份方案（RAID / 网络 / OS / 分组）批量套用到多台机器。

    Request Body:
        serials: 序列号数组（必填；空数组表示全部）
        patch:  要写入的字段（raid_spec / network / os_id / install_status ...）

    典型用法：现场一个机柜 20 台同规格机器，RAID 方案和网段模板填一次批量套用，
    只有 hostname 和 IP 逐台不同。
    """
    data = payload or {}
    serials = data.get("serials")
    patch = data.get("patch") or {}
    if not isinstance(patch, dict) or not patch:
        raise HTTPException(status_code=400, detail="必须提供 patch 对象")
    if serials is not None and not isinstance(serials, list):
        raise HTTPException(status_code=400, detail="serials 必须是数组")
    reg = _registry()
    targets = [str(s).strip() for s in (serials or []) if str(s).strip()]
    rows = [storage.get_pxe_machine(s) for s in targets] if targets else \
        [storage.get_pxe_machine(r["serial_number"]) for r in storage.list_pxe_machines()]
    updated: list[str] = []
    failed: list[dict[str, str]] = []
    for row in rows:
        if row is None:
            continue
        try:
            if reg.upsert(row["serial_number"], patch) is None:
                raise ValueError("档案不存在")
            updated.append(row["serial_number"])
        except Exception as exc:  # noqa: BLE001 - 单台失败不中断整批
            failed.append({"serial": row["serial_number"], "error": str(exc)})
    return {"ok": not failed, "updated": len(updated), "total": len(rows),
            "serials": updated, "failed": failed}


# ============================ 批量装机任务 ============================

@router.post("/pxe-local/provision/jobs")
async def create_provision_jobs(payload: dict[str, Any]) -> dict[str, Any]:
    """一键开刷：为选中的多台机器创建批量装机任务。

    Request Body:
        serials:        序列号数组（必填）
        timeout_minutes: 等装机完成的超时（默认 45）
        restore_boot:   装完后是否把启动顺序恢复成硬盘（默认 true）
        skip_raid:      跳过带外建 RAID（默认 false；%pre CLI 仍会执行）

    每台机器一个任务：单台失败/超时不影响其它机器的结果汇总，也便于单独重跑。
    """
    data = payload or {}
    serials = data.get("serials")
    if not isinstance(serials, list) or not serials:
        raise HTTPException(status_code=400, detail="必须提供 serials 数组")
    try:
        timeout = float(data.get("timeout_minutes") or 45)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="timeout_minutes 必须是数字") from None
    from ... import provision
    result = provision.submit_provision(
        serials=[str(s) for s in serials],
        timeout_minutes=timeout,
        restore_boot=bool(data.get("restore_boot", True)),
        skip_raid=bool(data.get("skip_raid", False)),
    )
    return {"ok": result["ok"], "submitted": result["submitted"],
            "failed": result["failed"],
            "tasks": [{"id": t["id"], "targets": t["targets"], "status": t["status"]}
                      for t in result["tasks"]]}


@router.get("/pxe-local/provision/jobs")
async def list_provision_jobs(limit: int = 50) -> dict[str, Any]:
    """批量装机任务列表（倒序）。"""
    tasks = storage.list_tasks(limit=min(max(int(limit or 50), 1), 200),
                              kind="pxe_provision")
    return {"ok": True, "count": len(tasks), "items": tasks}


@router.get("/pxe-local/provision/status")
async def provision_status() -> dict[str, Any]:
    """装机看板数据：按状态分组的机器 + 任务进度 + 最近传输。"""
    reg = _registry()
    machines_list = reg.list()
    counts = reg.counts()
    tasks = storage.list_tasks(limit=20, kind="pxe_provision")
    running = [t for t in tasks if t.get("status") in ("pending", "running")]
    return {
        "ok": True,
        "counts": counts,
        "total": len(machines_list),
        "machines": machines_list,
        "tasks": tasks,
        "running_tasks": len(running),
    }


# ============================ 安装源文件上传 ============================

def _safe_upload_name(filename: str | None) -> str:
    """清洗上传目标：允许安全的**相对子路径**，拒绝越权与隐藏文件。

    Windows 的 wimboot 五件套按 ``x64/bootmgr``、``x64/boot/bcd`` 这样的
    目录结构摆放（netboot.xyz 的 ``${win_base_url}/${win_arch}/...``），
    只允许扁平文件名时运营方就没法经界面上传，只能手工 FTP。

    安全性不依赖这里的清洗：落盘后仍有一次 ``real.relative_to(root)``
    包含性校验（见 ``upload_pxe_file`` 尾部），这里只是把明显非法的请求
    提前挡掉并给出可读错误。
    """
    raw = (filename or "").strip().replace("\\", "/")
    if not raw:
        raise HTTPException(status_code=400, detail="文件名不能为空")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise HTTPException(status_code=400, detail=f"非法路径（绝对路径）：{raw}")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise HTTPException(status_code=400, detail=f"非法路径：{raw}")
    if any(p.startswith(".") for p in parts):
        raise HTTPException(status_code=400, detail=f"非法路径（含隐藏文件）：{raw}")
    return "/".join(parts)


def _dedup_target(root: Path, name: str) -> Path:
    """同名避让：``_1`` / ``_2`` …；带子路径时只避让最后一段并建好父目录。"""
    parts = [p for p in name.split("/") if p]
    parent = root.joinpath(*parts[:-1]) if len(parts) > 1 else root
    parent.mkdir(parents=True, exist_ok=True)
    stem, suffix = Path(parts[-1]).stem, Path(parts[-1]).suffix
    dst = parent / parts[-1]
    if not dst.exists():
        return dst
    for i in range(1, 1000):
        candidate = parent / f"{stem}_{i}{suffix}"
        if not candidate.exists():
            return candidate
    raise HTTPException(status_code=409, detail="同名文件过多，请先清理目录")


@router.post("/pxe-local/files/{role}")
async def upload_pxe_file(role: str, file: UploadFile = File(...)) -> dict[str, Any]:
    """往 PXE 安装源目录上传文件。

    - ``images``：内核/initrd/ISO 解压树（上限 8 GB）
    - ``unattended``：无人值守应答文件（上限 32 MB）
    - ``soft``：RAID CLI 工具包等装机辅助文件（上限 512 MB），
      客户端可经 ``/pxe/soft/<文件名>`` 下载

    流式写入 + 文件名清洗 + 落盘后二次校验目录包含，异常时清理半成品。
    """
    if role not in _UPLOAD_ROLES:
        raise HTTPException(status_code=400,
                            detail=f"未知目录：{role}（可选 {'/'.join(_UPLOAD_ROLES)}）")
    root_fn, max_bytes = _UPLOAD_ROLES[role]
    root = Path(root_fn()).resolve()
    root.mkdir(parents=True, exist_ok=True)

    name = _safe_upload_name(file.filename)
    declared = file.size
    if declared and declared > max_bytes:
        raise HTTPException(status_code=413,
                            detail=f"文件过大：{declared / 1024 ** 2:.1f}MB 超过上限 "
                                   f"{max_bytes / 1024 ** 2:.0f}MB")
    usage = shutil.disk_usage(str(root))
    if usage.free <= max(256 * 1024 ** 2, max_bytes // 4):
        raise HTTPException(status_code=507,
                            detail=f"目标磁盘剩余空间不足（{usage.free / 1024 ** 3:.2f}GB）")

    dst = _dedup_target(root, name)
    written = 0
    try:
        with open(dst, "wb") as out:
            while True:
                chunk = await file.read(_CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"文件超过上限 {max_bytes / 1024 ** 2:.0f}MB，已中止")
                out.write(chunk)
    except BaseException:
        try:
            dst.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        await file.close()

    real = dst.resolve()
    try:
        rel = real.relative_to(root)
    except ValueError as exc:
        real.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="非法目标路径") from exc

    return {
        "ok": True,
        "role": role,
        "name": real.name,
        "size": written,
        "path": str(real),
        "url": f"/pxe/{role}/{rel.as_posix()}",
    }


# ============================ 装机方案 ============================
# 方案 = 分区定义 + 用户密码 + 网络 + RAID %pre + 安装脚本预览参数，
# 按系统镜像版本（os_type + version）组织。装机渲染时按优先级选一条，
# 选不到退回全局默认值（pxe_provision.*）。


@router.get("/pxe-local/install-plans")
async def list_install_plans(os_type: str = "") -> dict[str, Any]:
    """装机方案列表；``os_type`` 可选，只返回该系统（含 version 为空的通用方案）。"""
    from ...pxe_local import install_plans
    return {
        "ok": True,
        "items": install_plans.list_plans(os_type),
        "bindings": install_plans.bindings(),
    }


@router.post("/pxe-local/install-plans")
async def create_install_plan(payload: dict[str, Any]) -> dict[str, Any]:
    """新建装机方案。``admin_password`` 留空表示用全局默认 root 密码。"""
    from ...pxe_local import install_plans
    try:
        plan = install_plans.save_plan(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        # 方案名唯一：重名要回 400 让页面提示，而不是 500 + 一串 traceback
        raise HTTPException(status_code=400,
                            detail="方案名称已存在，请换一个") from exc
    return {"ok": True, "plan": plan}


@router.get("/pxe-local/install-plans/{plan_id}")
async def read_install_plan(plan_id: int) -> dict[str, Any]:
    from ...pxe_local import install_plans
    plan = install_plans.get_plan(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
    return {"ok": True, "plan": plan}


@router.put("/pxe-local/install-plans/{plan_id}")
async def write_install_plan(plan_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """更新装机方案；``admin_password`` 留空表示保持原密码不变。"""
    from ...pxe_local import install_plans
    if install_plans.get_plan(plan_id) is None:
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
    data = dict(payload or {})
    data["id"] = plan_id
    try:
        plan = install_plans.save_plan(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "plan": plan}


@router.delete("/pxe-local/install-plans/{plan_id}")
async def remove_install_plan(plan_id: int) -> dict[str, Any]:
    from ...pxe_local import install_plans
    if not install_plans.delete_plan(plan_id):
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
    return {"ok": True, "deleted": plan_id}


@router.post("/pxe-local/install-plans/{plan_id}/default")
async def mark_default_install_plan(plan_id: int) -> dict[str, Any]:
    from ...pxe_local import install_plans
    plan = install_plans.set_default(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
    return {"ok": True, "plan": plan}


@router.put("/pxe-local/provision/plan-bindings")
async def write_plan_bindings(payload: dict[str, Any]) -> dict[str, Any]:
    """保存「镜像版本 → 装机方案」绑定表：``{os_type: plan_id}``。

    PXE 服务页「镜像版本选择」表里逐系统选的那一列就是写这里。
    """
    from ...pxe_local import install_plans
    return {"ok": True, "bindings": install_plans.save_bindings(payload or {})}


@router.post("/pxe-local/install-plans/preview-script")
async def preview_plan_install_script(payload: dict[str, Any]) -> dict[str, Any]:
    """按装机方案渲染安装脚本（不落盘）。

    Body: ``{plan_id, iso_id?, hostname?, network?}``；
    分区 / 密码 / 用户 / 时区 / DNS 全部取自方案，network 可临时覆盖。
    """
    from ...pxe_local import install_plans
    plan_id = (payload or {}).get("plan_id")
    if not plan_id:
        raise HTTPException(status_code=400, detail="缺少 plan_id")
    plan = install_plans.get_plan(int(plan_id))
    if plan is None:
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")

    body: dict[str, Any] = {"plan_id": int(plan_id)}
    if plan.get("script_os_id"):
        body["os_id"] = plan["script_os_id"]
    if (payload or {}).get("iso_id"):
        body["iso_id"] = payload["iso_id"]
    if (payload or {}).get("hostname"):
        body["hostname"] = payload["hostname"]
    # 方案里配了静态网络就用方案的；请求体显式带了 network 则临时覆盖
    body["network"] = (payload or {}).get("network") or plan.get("network") or {"dhcp": True}
    return _render_install_script(body)


@router.post("/pxe-local/install-plans/preview-raid")
async def preview_plan_raid_script(payload: dict[str, Any]) -> dict[str, Any]:
    """按装机方案里的 RAID 规格渲染 kickstart %pre 片段。"""
    from ...pxe_local import install_plans, raid

    plan_id = (payload or {}).get("plan_id")
    if not plan_id:
        raise HTTPException(status_code=400, detail="缺少 plan_id")
    plan = install_plans.get_plan(int(plan_id))
    if plan is None:
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")

    spec = dict(plan.get("raid_spec") or {})
    if not spec.get("level") or not spec.get("drives"):
        raise HTTPException(status_code=400, detail="该方案还没配 RAID 规格（级别 / 成员盘）")

    body = dict(spec)
    body["soft_base_url"] = str((payload or {}).get("soft_base_url") or "")
    plan_obj = raid.RaidPlan.from_dict(body)
    return {
        "ok": True,
        "pre_script": raid.render_pre_script(plan_obj, soft_base_url=body["soft_base_url"]),
        "errors": plan_obj.validate(),
    }
