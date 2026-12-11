"""任务编排：把带外动作变成可追踪的异步任务。

- 每个动作落库为一条 Task（pending → running → success/failed/partial/stopped）
- 支持对已存在的任务重新执行（启动）与取消（停止）
- asyncio.Semaphore 控制单批并发（BMC 并发能力有限）
- 单台失败不中断整批，失败原因写入 message
"""

from __future__ import annotations

import asyncio
import ipaddress
from typing import Any, Awaitable, Callable
from urllib.parse import quote

from . import config, credentials, discovery, pxe as pxe_svc, registry, storage
from .adapters.base import NotSupported
from .adapters.redfish import AuthError, _brief
from .catalog import match_model
from .models import IdentifyResult, ModelMatch, RaidSpec, ServerState

_sem: asyncio.Semaphore | None = None

# 正在运行的任务句柄：task_id → asyncio.Task（供停止/查重）
_RUNNING: dict[str, asyncio.Task] = {}

# op_factory: 接收已连接的 adapter，返回一个 awaitable；返回值会作为任务结果留存
OpFactory = Callable[[Any], Awaitable[Any]]


def _select_source_ip(target_ip: str) -> str:
    """根据目标 IP 动态选择最合适的本机 IP 作为服务地址。

    策略：选择与目标 IP 同网段的本机 IP，确保网络路径最短、可达性最高。
    若目标 IP 为 0.0.0.0 或无法解析，则回退到 config.HOST。
    """
    if not target_ip or target_ip in ("0.0.0.0", "::"):
        return config.HOST

    try:
        target = ipaddress.ip_address(target_ip)
        if target.version != 4:
            return config.HOST

        # 收集本机所有 IPv4 地址（排除回环、链路本地、unspecified）
        candidates = []
        try:
            hostname = __import__("socket").gethostname()
            for ip_str in __import__("socket").gethostbyname_ex(hostname)[2]:
                addr = ipaddress.ip_address(ip_str)
                if (
                    addr.version == 4
                    and not addr.is_loopback
                    and not addr.is_unspecified
                    and not addr.is_link_local
                ):
                    candidates.append((str(addr), int(target == addr)))
        except Exception:
            pass

        if not candidates:
            return config.HOST

        # 优先完全匹配，其次同网段
        def _score(item: tuple[str, int]) -> tuple[int, int, str]:
            ip_str, exact = item
            addr = ipaddress.ip_address(ip_str)
            try:
                net = ipaddress.ip_network(f"{ip_str}/24", strict=False)
                same_net = int(target in net)
            except Exception:
                same_net = 0
            # 返回 (是否精确匹配, 是否同网段, IP字符串)
            # 排序时：精确匹配优先，然后同网段优先，最后按 IP 字符串排序
            return (exact ^ 1, same_net ^ 1, ip_str)

        candidates.sort(key=_score)
        return candidates[0][0]
    except Exception:
        return config.HOST


def _media_base(target_ip: str = "") -> str:
    """BMC 侧访问本机 ISO 服务的地址（虚拟媒体用）。

    如果提供了 target_ip，则动态选择与目标同网段的源 IP。
    """
    if config.MEDIA_BASE_URL:
        return config.MEDIA_BASE_URL.rstrip("/")
    src_ip = _select_source_ip(target_ip) if target_ip else config.HOST
    return f"http://{src_ip}:{config.PORT}"


def _iso_url(iso_name: str, target_ip: str = "") -> str:
    """把 ISO 文件名拼成本机可被 BMC 拉取的 URL。"""
    return f"{_media_base(target_ip)}/media/iso/{quote(iso_name)}"


def _semaphore() -> asyncio.Semaphore:
    global _sem
    if _sem is None:
        _sem = asyncio.Semaphore(config.MAX_CONCURRENCY)
    return _sem


async def _run_one(record: dict[str, Any], op: OpFactory) -> tuple[str, Any]:
    """执行单台操作，返回 (结果文本, 返回值)；异常转成可读消息。

    凭据解析：记录自带账号密码优先，否则用「默认密码配置」中的厂商默认值；
    vendor 为 generic（扫描未能识别厂商）时依次尝试各厂商默认凭据，
    避免浪潮老版本认证失败返回 500 导致操作直接失败。
    成功后把凭据记入运行期缓存，批量操作时同一台设备不再重复试探。
    """
    vendor = record.get("vendor") or "generic"
    host = record.get("host") or ""
    record_user = record.get("username") or ""

    cached = credentials.known(host) if host else None
    if cached and (not record_user or record_user == cached[1]):
        candidates = [(cached[1], cached[2])]
    else:
        candidates = credentials.candidates_for_record(record)

    if not candidates:
        return (
            f"失败：厂商 {vendor} 未配置默认凭据，"
            "请在「配置 → iBMC 默认密码配置」中设置账号密码后重试",
            None,
        )

    tried: list[str] = []
    last_auth_err = ""
    for username, password in candidates:
        tried.append(username)
        adapter = registry.build({**record, "username": username}, password)
        try:
            async with adapter:
                value = await op(adapter)
            if host:
                credentials.remember(host, vendor, username, password)
            storage.touch_bmc(record["id"])
            return "ok", value
        except NotSupported as exc:
            return f"不支持：{exc.hint or exc.feature}", None
        except AuthError as exc:
            # 凭据不对：记录后尝试下一组候选，并清除可能已失效的缓存
            last_auth_err = str(exc)
            credentials.forget(host)
            continue
        except Exception as exc:  # noqa: BLE001 - 面向运维，需把原因回显给用户
            return f"失败：{exc.__class__.__name__}: {_brief(exc)}", None

    return (
        f"认证失败：已尝试账号 {', '.join(tried)}。{last_auth_err}"
        "请核对该厂商的默认账号密码配置。",
        None,
    )


async def _run(task_id: str, bmc_ids: list[str], op: OpFactory) -> None:
    try:
        storage.update_task(task_id, status="running", progress=5)
        ok, fail, messages = 0, 0, []
        results: dict[str, Any] = {}
        total = len(bmc_ids) or 1
        sem = _semaphore()

        async def guarded(bmc_id: str) -> tuple[str, tuple[str, Any]]:
            record = storage.get_bmc(bmc_id)
            if not record:
                return bmc_id, ("失败：BMC 不存在", None)
            async with sem:
                return bmc_id, await _run_one(record, op)

        outs = await asyncio.gather(*(guarded(b) for b in bmc_ids))
        for idx, (bmc_id, (result, value)) in enumerate(outs, start=1):
            if result == "ok":
                ok += 1
            else:
                fail += 1
            messages.append(f"{bmc_id[:8]}: {result}")
            if value is not None:
                results[bmc_id] = value
            storage.update_task(task_id, progress=int(idx / total * 100))

        status = "success" if fail == 0 else ("failed" if ok == 0 else "partial")
        fields: dict[str, Any] = {
            "status": status,
            "progress": 100,
            "message": f"成功 {ok} / 失败 {fail}；" + " | ".join(messages[:20]),
        }
        if results:
            fields["result"] = {"per_bmc": results}
        storage.update_task(task_id, **fields)
    except asyncio.CancelledError:
        storage.update_task(task_id, status="stopped", message="任务已人工停止")
        raise
    finally:
        _RUNNING.pop(task_id, None)


async def _run_pxe(task_id: str, params: dict[str, Any]) -> None:
    """PXE 安装任务执行体：生成 PXE 引导配置，分发 ISO 供无 iBMC 机器网络装机。

    与 _run 不同，此流程不依赖任何 BMC，仅操作本机 PXE 配置与 ISO 服务。
    """
    try:
        storage.update_task(task_id, status="running", progress=10)
        iso_name = params.get("iso_name") or ""
        kernel = params.get("kernel") or ""
        initrd = params.get("initrd") or ""
        append = params.get("append") or ""

        if not iso_name:
            raise ValueError("PXE 安装需要指定 ISO 镜像")

        # 校验 ISO 存在
        iso_path = pxe_svc.iso_dir() / iso_name
        if not iso_path.is_file():
            raise ValueError(f"ISO 镜像不存在：{iso_name}（目录 {pxe_svc.iso_dir()}）")

        storage.update_task(task_id, progress=40, message=f"正在生成 PXE 配置：{iso_name}")

        # 生成 pxelinux.cfg/default
        cfg = pxe_svc.generate_pxe_config(iso_name, kernel=kernel, initrd=initrd, append=append)

        storage.update_task(task_id, progress=80, message="PXE 配置已生成，等待目标机器网络引导…")

        result = {
            "iso": cfg["iso"],
            "iso_url": cfg["iso_url"],
            "config_path": cfg["config_path"],
            "pxe_content": cfg["content"],
            "media_base_url": pxe_svc.media_base_url(),
            "note": "请手动上电目标机器并设置网络启动（PXE），机器将从该 ISO 引导安装。",
        }
        storage.update_task(
            task_id,
            status="success",
            progress=100,
            message=f"PXE 配置已就绪：{iso_name}，{pxe_svc.media_base_url()}",
            result={"pxe": result},
        )
    except asyncio.CancelledError:
        storage.update_task(task_id, status="stopped", message="任务已人工停止")
        raise
    except Exception as exc:  # noqa: BLE001
        storage.update_task(task_id, status="failed", progress=100,
                            message=f"PXE 配置失败：{exc.__class__.__name__}: {exc}")
    finally:
        _RUNNING.pop(task_id, None)


def submit(kind: str, bmc_ids: list[str], params: dict[str, Any], op: OpFactory) -> dict[str, Any]:
    """创建任务并异步执行，立即返回任务记录。"""
    task = storage.add_task(kind, bmc_ids, params)
    _RUNNING[task["id"]] = asyncio.create_task(_run(task["id"], bmc_ids, op))
    return task


def start(task_id: str) -> dict[str, Any]:
    """启动 / 重新执行一个任务（已完成或已停止的任务会被重新跑一遍）。"""
    task = storage.get_task(task_id)
    if not task:
        raise KeyError(task_id)
    handle = _RUNNING.get(task_id)
    if handle and not handle.done():
        return task
    storage.update_task(task_id, status="pending", progress=0, message="", result=None)
    if task["kind"] == "pxe_install":
        _RUNNING[task_id] = asyncio.create_task(_run_pxe(task_id, task["params"]))
    else:
        op = _build_op(task["kind"], task["params"])
        _RUNNING[task_id] = asyncio.create_task(_run(task_id, task["targets"], op))
    fresh = storage.get_task(task_id)
    assert fresh is not None
    return fresh


def stop(task_id: str) -> dict[str, Any]:
    """停止正在运行（或排队中）的任务。"""
    task = storage.get_task(task_id)
    if not task:
        raise KeyError(task_id)
    handle = _RUNNING.get(task_id)
    if handle and not handle.done():
        handle.cancel()
        storage.update_task(task_id, status="stopped", message="已请求停止")
    elif task["status"] in ("pending", "running"):
        storage.update_task(task_id, status="stopped", message="任务已停止")
    fresh = storage.get_task(task_id)
    assert fresh is not None
    return fresh


# --------------------------- 动作实现 / 重建 ---------------------------

async def _op_collect(adapter: Any) -> dict[str, Any]:
    """采集机器配置：信息 + 库存明细 + 机型库匹配。"""
    info = await adapter.get_info()
    try:
        inventory = await asyncio.wait_for(
            adapter.get_inventory(), timeout=config.HARDWARE_COLLECT_TIMEOUT,
        )
    except NotSupported:
        inventory = None
    except asyncio.TimeoutError:
        inventory = {"warnings": [
            f"完整库存采集超时（{config.HARDWARE_COLLECT_TIMEOUT:g} 秒），已返回基本信息",
        ]}

    # 纠正厂商：扫描阶段常只能拿到 generic（浪潮固件未认证时不暴露 Vendor/Product），
    # 而认证后 ComputerSystem 里有 Manufacturer=Inspur。不回写就会一直用通用
    # RedfishAdapter，错失厂商适配（老固件 Vmedia、下电时 500 等兼容处理），
    # 机型匹配也因 vendor 不对而降低命中优先级。
    record = getattr(adapter, "record", None) or {}
    vendor = record.get("vendor") or "generic"
    detected = discovery.match_vendor(
        str(info.get("manufacturer") or ""), str(info.get("model") or "")
    )
    if vendor in ("", "generic") and detected not in ("", "generic"):
        bmc_id = record.get("id")
        if bmc_id:
            storage.update_bmc(bmc_id, {"vendor": detected})
        adapter.record = {**record, "vendor": detected}
        vendor = detected

    entry = match_model(info.get("model"), vendor)
    match: dict[str, Any] = {"matched": False}
    if entry:
        match = {
            "matched": True,
            "key": entry["key"],
            "name": entry["name"],
            "vendor": entry["vendor"],
            "detail": entry,
        }
    elif info.get("model"):
        # 未命中机型库时留下线索：让用户知道是"库中没有该型号"而非"没采到型号"
        match["unmatched_model"] = str(info.get("model"))
    return {"state": info, "model_match": match, "inventory": inventory}


def _op_provision(params: dict[str, Any]) -> OpFactory:
    """装机：支持多种引导方式和 ISO 来源，集成无人值守自动安装。
    
    支持的引导方式：
    - cd: 虚拟光驱引导（通过 iBMC 挂载 ISO）
    - pxe: PXE 网络引导
    
    支持的 ISO 来源：
    - iso_name: ISO 目录中的文件名
    - iso_url: 可访问的 URL
    - iso_path: 本地文件路径
    
    自动化安装：
    - 根据 os_id 自动生成无人值守配置（Windows Autounattend / Linux Kickstart/Preseed）
    - 通过 HTTP 服务提供配置文件
    - PXE 引导时注入启动参数
    - CD 引导时注入到 ISO 或通过内核参数传递
    
    完整流程：
    1. 准备 ISO（复制到服务目录或直接使用 URL）
    2. 生成无人值守安装配置
    3. 根据引导方式执行不同操作（注入配置）
    4. 上电或重启
    5. 等待安装完成（可选）
    6. 清理（可选）
    """
    iso_name = params.get("iso_name")
    iso_url = params.get("iso_url")
    iso_path = params.get("iso_path")
    os_id = params.get("os_id")
    hostname = params.get("hostname")
    boot_method = params.get("boot_method", "cd")
    auto_cleanup = params.get("auto_cleanup", False)
    cleanup_delay = params.get("cleanup_delay", 1800)
    
    # 无人值守安装参数：密码留空则用「默认密码」页配置的系统级操作系统密码
    admin_password = credentials.resolve_os_password(params.get("admin_password") or "")
    network = params.get("network")
    partition = params.get("partition")
    timezone = params.get("timezone", "Asia/Shanghai")
    extra_params = params.get("extra_params")

    async def op(adapter: Any) -> dict[str, Any]:
        # 阶段1: 准备 ISO
        # 注意：闭包里不能给外层的 iso_name 赋值，否则 Python 会把它当成本地变量，
        # 下面 elif 读它直接 UnboundLocalError。复制来的 ISO 名另存 resolved_name。
        actual_iso_url = iso_url
        resolved_name = iso_name

        if iso_path:
            # 本地文件路径，复制到服务目录
            from . import pxe as pxe_svc
            copy_result = pxe_svc.copy_local_iso_to_service(iso_path)
            actual_iso_url = copy_result["url"]
            resolved_name = copy_result["name"]
        elif resolved_name and not actual_iso_url:
            # ISO 目录中的文件
            from . import pxe as pxe_svc
            # 根据 BMC IP 动态选择服务地址
            bmc_ip = getattr(adapter, "host", "")
            actual_iso_url = pxe_svc.iso_url(resolved_name, bmc_ip)
        
        if not actual_iso_url:
            raise ValueError("必须提供 iso_name、iso_url 或 iso_path 之一")
        
        result = {
            "os_id": os_id,
            "iso_url": actual_iso_url,
            "iso_name": resolved_name,
            "hostname": hostname,
            "boot_method": boot_method,
        }
        
        # 阶段2: 生成无人值守安装配置
        unattended_info = None
        if os_id and hostname:
            try:
                from . import unattended
                # 根据 BMC IP 动态选择服务地址
                bmc_ip = getattr(adapter, "host", "")
                unattended_info = unattended.generate_unattended_config(
                    os_id=os_id,
                    hostname=hostname,
                    admin_password=admin_password,
                    network=network,
                    partition=partition,
                    timezone=timezone,
                    extra_params=extra_params,
                    target_ip=bmc_ip,
                )
                result["unattended"] = {
                    "task_id": unattended_info["task_id"],
                    "config_type": unattended_info["config_type"],
                    "config_url": unattended_info["config_url"],
                    "boot_parameter": unattended_info["boot_parameter"],
                }
            except Exception as e:
                result["unattended_error"] = str(e)
        
        # 阶段3: 根据引导方式执行不同操作
        if boot_method == "cd":
            # 虚拟光驱引导
            await adapter.mount_media(actual_iso_url)
            await adapter.set_boot("cd", once=True)
            result["phase"] = "cd_boot_prepared"
            
            # 如果有无人值守配置，记录启动参数
            if unattended_info and unattended_info.get("boot_parameter"):
                result["boot_parameter"] = unattended_info["boot_parameter"]
                result["note"] = f"CD 引导启动参数: {unattended_info['boot_parameter']}"
                
        elif boot_method == "pxe":
            # PXE 网络引导
            from . import pxe as pxe_svc
            
            # 生成 PXE 配置，注入无人值守参数
            append_params = ""
            if unattended_info and unattended_info.get("boot_parameter"):
                append_params = unattended_info["boot_parameter"]
            
            pxe_config = pxe_svc.generate_pxe_config(
                iso_name=resolved_name or "install.iso",
                append=append_params,
            )
            
            result["pxe_config"] = pxe_config
            result["phase"] = "pxe_boot_prepared"
            
            await adapter.set_boot("pxe", once=True)
        else:
            raise ValueError(f"不支持的引导方式：{boot_method}")
        
        # 阶段4: 上电或重启
        try:
            power_state = str(await adapter.get_power()).lower()
        except Exception:
            power_state = "unknown"
        action = "cycle" if "on" in power_state else "on"
        await adapter.set_power(action)
        result["power_action"] = action
        result["phase"] = "installing"
        
        # 阶段5: 等待安装完成并清理（可选）
        if auto_cleanup:
            import asyncio
            await asyncio.sleep(cleanup_delay)
            
            try:
                if boot_method == "cd":
                    await adapter.unmount_media()
                await adapter.set_boot("hdd", once=False)
                await adapter.set_power("reset")
                result["phase"] = "completed"
                result["cleanup"] = "success"
            except Exception as e:
                result["cleanup"] = f"failed: {e}"
        
        return result

    return op


def _build_op(kind: str, params: dict[str, Any]) -> OpFactory:
    """从任务类型 + 参数重建操作函数，用于重新执行（启动）任务。"""
    if kind == "power":
        return lambda a: a.set_power(params["action"])
    if kind == "boot":
        return lambda a: a.set_boot(params["device"], params.get("once", True))
    if kind == "media":
        if params.get("eject"):
            return lambda a: a.unmount_media()
        return lambda a: a.mount_media(params["iso_url"])
    if kind == "raid":
        spec = RaidSpec(**params["spec"])
        return lambda a: a.create_raid(spec)
    if kind == "collect":
        return _op_collect
    if kind == "provision":
        return _op_provision(params)
    if kind == "pxe_provision":
        # 物理机批量装机（带外建 RAID → PXE 引导 → 等 %post 回调）
        from . import provision
        return provision.build_op(params)
    if kind == "firmware":
        url = params["url"]
        return lambda a: a.update_firmware(url)
    if kind == "bios":
        attributes = params.get("attributes") or {}
        return lambda a: a.set_bios(attributes)
    raise NotSupported(kind, f"未知任务类型 {kind}，无法启动")


# --------------------------- 常用动作封装 ---------------------------

def power(bmc_ids: list[str], action: str) -> dict[str, Any]:
    params = {"action": action}
    return submit("power", bmc_ids, params, _build_op("power", params))


def boot(bmc_ids: list[str], device: str, once: bool = True) -> dict[str, Any]:
    params = {"device": device, "once": once}
    return submit("boot", bmc_ids, params, _build_op("boot", params))


def media(bmc_ids: list[str], iso_url: str, eject: bool = False) -> dict[str, Any]:
    params = {"eject": True} if eject else {"iso_url": iso_url}
    return submit("media", bmc_ids, params, _build_op("media", params))


def raid(bmc_ids: list[str], spec: Any) -> dict[str, Any]:
    params = {"spec": spec.model_dump() if hasattr(spec, "model_dump") else spec}
    return submit("raid", bmc_ids, params, _build_op("raid", params))


def collect(bmc_ids: list[str]) -> dict[str, Any]:
    """采集机器配置任务：信息 + 库存明细 + 机型库匹配，结果留存到任务。"""
    return submit("collect", bmc_ids, {}, _build_op("collect", {}))


def firmware(bmc_ids: list[str], url: str) -> dict[str, Any]:
    """固件升级任务：通过 UpdateService.SimpleUpdate 挂载远程固件镜像。"""
    if not url:
        raise ValueError("固件升级需要提供固件镜像 URL")
    params = {"url": url}
    return submit("firmware", bmc_ids, params, _build_op("firmware", params))


def bios(bmc_ids: list[str], attributes: dict[str, Any]) -> dict[str, Any]:
    """BIOS 配置任务：批量写入 BIOS 属性（写入后通常需重启主机生效）。"""
    params = {"attributes": attributes or {}}
    return submit("bios", bmc_ids, params, _build_op("bios", params))


def provision(bmc_ids: list[str], params: dict[str, Any]) -> dict[str, Any]:
    """装机任务：虚拟媒体挂 ISO → 设一次性光驱引导 → 上电/重启。

    参照文档流程：挂载 VirtualMedia → 设置 BootSourceOverride → 重启；
    ISO 由本机 /media/iso/{name} 提供，BMC 需能从带外网访问本机地址。
    """
    iso_name = params.get("iso_name")
    iso_url = params.get("iso_url")
    if not iso_url:
        if not iso_name:
            raise ValueError("装机需要提供 iso_name（ISO 目录内文件）或 iso_url")
        if not (pxe_svc.iso_dir() / iso_name).exists():
            raise ValueError(f"ISO 镜像不存在：{iso_name}（目录 {pxe_svc.iso_dir()}）")
        iso_url = _iso_url(iso_name)

    full = {**params, "iso_url": iso_url}
    return submit("provision", bmc_ids, full, _build_op("provision", full))


def pxe_install(params: dict[str, Any]) -> dict[str, Any]:
    """PXE 批量装机任务：生成 PXE 引导配置，分发 ISO 供无 iBMC 机器网络安装。

    不依赖任何 BMC，目标机器需手动上电并从网络（PXE）引导。
    ISO 由本机 /media/iso/{name} 提供，pxelinux.cfg/default 写入 ISO 目录。
    """
    task = storage.add_task("pxe_install", [], params)
    _RUNNING[task["id"]] = asyncio.create_task(_run_pxe(task["id"], params))
    return task


async def _open_adapter(record: dict[str, Any]) -> Any:
    """按候选凭据依次尝试，返回已连接的适配器（供同步采集路径使用）。

    调用方负责 close()。命中运行期缓存时只用已验证的那组凭据，避免对
    HTTPS 并发上限很低的老 BMC（如浪潮 ISBMC）反复建连。
    全部凭据失败时抛出最后一个异常，并带上已尝试账号，便于前端给出准确提示。
    """
    vendor = record.get("vendor") or "generic"
    host = record.get("host") or ""
    record_user = record.get("username") or ""

    cached = credentials.known(host) if host else None
    if cached and (not record_user or record_user == cached[1]):
        candidates = [(cached[1], cached[2])]
    else:
        candidates = credentials.candidates_for_record(record)

    if not candidates:
        raise NotSupported(
            "credentials",
            f"厂商 {vendor} 未配置默认凭据，请在「配置 → iBMC 默认密码配置」中设置账号密码",
        )

    tried: list[str] = []
    last_err: Exception | None = None
    for username, password in candidates:
        tried.append(username)
        adapter = registry.build({**record, "username": username}, password)
        try:
            await adapter.connect()
            if host:
                credentials.remember(host, vendor, username, password)
            return adapter
        except Exception as exc:  # noqa: BLE001
            await adapter.close()
            if isinstance(exc, AuthError):
                last_err = exc
                credentials.forget(host)
                continue
            raise
    raise AuthError(
        f"认证失败：已尝试账号 {', '.join(tried)}。{last_err or ''}"
        "请核对该厂商的默认账号密码配置。"
    )


async def collect_state(bmc_id: str) -> ServerState:
    """同步采集一台服务器的信息（接口直接返回，不走任务队列）。"""
    record = storage.get_bmc(bmc_id)
    if not record:
        raise KeyError(bmc_id)
    adapter = await _open_adapter(record)
    try:
        info = await adapter.get_info()
    finally:
        await adapter.close()
    storage.touch_bmc(bmc_id)
    return ServerState(**info)


async def identify(bmc_id: str) -> IdentifyResult:
    """机型识别：采集信息 + 库存明细，并匹配机型库。

    任一环节失败不致命：库存采集失败时 inventory 置空，仍返回机型匹配结果。
    """
    record = storage.get_bmc(bmc_id)
    if not record:
        raise KeyError(bmc_id)
    adapter = await _open_adapter(record)
    try:
        info = await adapter.get_info()
        try:
            inventory = await asyncio.wait_for(
                adapter.get_inventory(), timeout=config.HARDWARE_COLLECT_TIMEOUT,
            )
        except NotSupported:
            inventory = None
        except asyncio.TimeoutError:
            inventory = {"warnings": [
                f"完整库存采集超时（{config.HARDWARE_COLLECT_TIMEOUT:g} 秒），已返回基本信息",
            ]}
    finally:
        await adapter.close()
    storage.touch_bmc(bmc_id)

    # 识别成功后纠正厂商（扫描阶段可能只拿到 generic），便于后续操作走正确适配器
    vendor = record.get("vendor") or "generic"
    manufacturer = str(info.get("manufacturer") or "")
    model = str(info.get("model") or "")
    detected = discovery.match_vendor(manufacturer, model)
    if vendor in ("", "generic") and detected not in ("", "generic"):
        storage.update_bmc(bmc_id, {"vendor": detected})
        record = {**record, "vendor": detected}

    state = ServerState(**info)
    entry = match_model(info.get("model"), record.get("vendor"))
    match = (
        ModelMatch(matched=True, key=entry["key"], name=entry["name"], vendor=entry["vendor"], detail=entry)
        if entry
        else ModelMatch(matched=False)
    )
    return IdentifyResult(bmc_id=bmc_id, state=state, model_match=match, inventory=inventory)
