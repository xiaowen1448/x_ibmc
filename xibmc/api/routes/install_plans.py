"""装机方案、默认参数、RAID 预览与安装脚本接口。"""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException

from ... import install_plans, media, provisioning, raid, storage, unattended
from ...imaging.iso_catalog import ISOCatalog

router = APIRouter()


@router.get("/provision/defaults")
async def read_provision_defaults() -> dict[str, Any]:
    return {"ok": True, "defaults": provisioning.public_defaults()}


@router.put("/provision/defaults")
async def write_provision_defaults(payload: dict[str, Any]) -> dict[str, Any]:
    data = dict(payload or {})
    if "admin_password" in data and not str(data.get("admin_password") or "").strip():
        data.pop("admin_password")
    if data.get("partition_plan"):
        from ... import partition
        errors = partition.validate(data["partition_plan"])
        if errors:
            raise HTTPException(status_code=400, detail="分区定义不合法：" + "；".join(errors))
    return {"ok": True, "defaults": provisioning.save_defaults(data)}


def _catalog_has_os(os_id: str) -> bool:
    from ...catalog.os_images import get_os
    return bool(get_os(os_id))


def _answer_filename(config_type: str, os_id: str, image_key: str) -> str:
    suffix = {
        "kickstart": "ks",
        "preseed": "preseed.cfg",
        "autoinstall": "user-data",
        "autounattend": "autounattend.xml",
        "autoyast": "autoinst.xml",
    }.get(config_type, "ks")
    return f"{(image_key or os_id or 'host').replace('/', '-')}-{suffix}"


def _script_warnings(content: str, config_type: str) -> list[str]:
    warnings: list[str] = []
    if config_type == "autounattend" and "<PlainText>true</PlainText>" in content:
        warnings.append("Windows AutoUnattend 的管理员密码以明文存放，请限制脚本目录访问权限")
    if config_type == "autoyast" and '<encrypted config:type="boolean">false' in content:
        warnings.append("AutoYaST 的 root 密码以明文存放，请限制脚本目录访问权限")
    if "inst.stage2" in content and "inst.repo" not in content:
        warnings.append("使用 inst.stage2 指向解压目录时，请确认该目录包含 Packages/repodata")
    return warnings


def _render_install_script(payload: dict[str, Any]) -> dict[str, Any]:
    data = dict(payload or {})
    catalog = ISOCatalog()
    os_id = str(data.get("os_id") or "").strip()
    iso_id = data.get("iso_id")
    record = None
    if iso_id:
        record = catalog.get(int(iso_id))
        if record is None:
            raise HTTPException(status_code=404, detail=f"ISO 不存在：{iso_id}")
        os_id = os_id or provisioning.resolve_os_id(record.id) or provisioning.resolve_os_id(record.os_family)

    plan_id = data.get("plan_id")
    config = provisioning.defaults()
    if plan_id:
        plan = install_plans.get_plan(int(plan_id))
        if plan is None:
            raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
        config = install_plans.effective(plan.get("os_type", ""), plan.get("version", ""))
        if not os_id and not iso_id:
            os_id = str(
                plan.get("script_os_id")
                or (f"{plan.get('os_type')}-{plan['version']}" if plan.get("version") else "")
                or plan.get("os_type") or ""
            )
    if os_id and not _catalog_has_os(os_id):
        os_id = provisioning.resolve_os_id(os_id) or os_id
    if not os_id:
        raise HTTPException(status_code=400, detail="无法确定操作系统：请传 iso_id 或可识别的 os_id")

    hostname = str(data.get("hostname") or "").strip() or f"host-{iso_id or os_id}"
    password = str(data.get("admin_password") or "") or config["admin_password"]
    username = str(data.get("username") or config.get("username") or "")
    partition = data.get("partition_plan") or data.get("partition") or config.get("partition_plan") or {"method": "automatic"}
    timezone = str(data.get("timezone") or config["timezone"])
    network = data.get("network") or config.get("plan_network") or {"dhcp": True}

    from ... import partition as partition_mod
    errors = partition_mod.validate(partition)
    if errors:
        raise HTTPException(status_code=400, detail="分区定义不合法：" + "；".join(errors))

    result = unattended.generate_unattended_config(
        os_id=os_id,
        hostname=hostname,
        admin_password=password,
        network=network,
        partition=partition,
        timezone=timezone,
        extra_params=config.get("extra_params") or {},
        persist=False,
        username=username,
        base_url=media.media_base_url(),
    )
    image_key = record.image_key if record is not None else ""
    return {
        "ok": True,
        "os_id": os_id,
        "iso_id": int(iso_id) if iso_id else None,
        "image_key": image_key,
        "config_type": result["config_type"],
        "filename": _answer_filename(result["config_type"], os_id, image_key),
        "content": result["config_content"],
        "boot_parameter": result.get("boot_parameter", ""),
        "warnings": _script_warnings(result["config_content"], result["config_type"]),
    }


@router.post("/install-script/preview")
async def preview_install_script(payload: dict[str, Any]) -> dict[str, Any]:
    return _render_install_script(payload)


@router.post("/install-script/save")
async def save_install_script(payload: dict[str, Any]) -> dict[str, Any]:
    preview = _render_install_script(payload)
    unattended.UNATTENDED_ROOT.mkdir(parents=True, exist_ok=True)
    target = unattended.UNATTENDED_ROOT / preview["filename"]
    target.write_text(preview["content"], encoding="utf-8")
    return {
        **preview,
        "path": str(target),
        "url": f"{media.media_base_url()}/api/unattended/{target.name}",
        "message": f"已保存 {target.name}",
    }


@router.post("/raid/validate")
async def validate_raid_plan(payload: dict[str, Any]) -> dict[str, Any]:
    plan = raid.RaidPlan.from_dict(payload)
    errors = plan.validate()
    return {"ok": not errors, "errors": errors, "summary": plan.summary()}


@router.post("/raid/preview")
async def preview_raid_pre_script(payload: dict[str, Any]) -> dict[str, Any]:
    plan = raid.RaidPlan.from_dict(payload)
    base = str((payload or {}).get("soft_base_url") or "")
    return {
        "ok": True,
        "pre_script": raid.render_pre_script(plan, soft_base_url=base),
        "errors": plan.validate(),
    }


@router.get("/install-plans")
async def list_install_plans(os_type: str = "") -> dict[str, Any]:
    return {"ok": True, "items": install_plans.list_plans(os_type), "bindings": install_plans.bindings()}


@router.post("/install-plans")
async def create_install_plan(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        plan = install_plans.save_plan(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=400, detail="方案名称已存在，请换一个") from exc
    return {"ok": True, "plan": plan}


@router.get("/install-plans/{plan_id}")
async def read_install_plan(plan_id: int) -> dict[str, Any]:
    plan = install_plans.get_plan(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
    return {"ok": True, "plan": plan}


@router.put("/install-plans/{plan_id}")
async def write_install_plan(plan_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if install_plans.get_plan(plan_id) is None:
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
    data = {**dict(payload or {}), "id": plan_id}
    try:
        plan = install_plans.save_plan(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "plan": plan}


@router.delete("/install-plans/{plan_id}")
async def remove_install_plan(plan_id: int) -> dict[str, Any]:
    if not install_plans.delete_plan(plan_id):
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
    return {"ok": True, "deleted": plan_id}


@router.post("/install-plans/{plan_id}/default")
async def mark_default_install_plan(plan_id: int) -> dict[str, Any]:
    plan = install_plans.set_default(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
    return {"ok": True, "plan": plan}


@router.put("/provision/plan-bindings")
async def write_plan_bindings(payload: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "bindings": install_plans.save_bindings(payload or {})}


@router.post("/install-plans/preview-script")
async def preview_plan_install_script(payload: dict[str, Any]) -> dict[str, Any]:
    plan_id = (payload or {}).get("plan_id")
    if not plan_id:
        raise HTTPException(status_code=400, detail="缺少 plan_id")
    plan = install_plans.get_plan(int(plan_id))
    if plan is None:
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
    body: dict[str, Any] = {
        "plan_id": int(plan_id),
        "network": (payload or {}).get("network") or plan.get("network") or {"dhcp": True},
    }
    for key in ("os_id", "iso_id", "hostname"):
        if (payload or {}).get(key):
            body[key] = payload[key]
    if plan.get("script_os_id"):
        body["os_id"] = plan["script_os_id"]
    return _render_install_script(body)


@router.post("/install-plans/preview-raid")
async def preview_plan_raid_script(payload: dict[str, Any]) -> dict[str, Any]:
    plan_id = (payload or {}).get("plan_id")
    if not plan_id:
        raise HTTPException(status_code=400, detail="缺少 plan_id")
    plan = install_plans.get_plan(int(plan_id))
    if plan is None:
        raise HTTPException(status_code=404, detail=f"装机方案不存在：{plan_id}")
    spec = plan.get("raid_spec")
    if not spec:
        raise HTTPException(status_code=400, detail="该方案未配置 RAID")
    return {
        "ok": True,
        "pre_script": raid.render_pre_script(
            raid.RaidPlan.from_dict(spec),
            soft_base_url=str((payload or {}).get("soft_base_url") or ""),
        ),
    }
