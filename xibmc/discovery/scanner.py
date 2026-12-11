"""扫描执行：目标展开 + 并发 TCP 探测 + Redfish 确认。

两条约束：
  - 目标数量：/20 前缀下限 + MAX_SCAN_HOSTS 上限，避免误填大网段打爆带外网；
  - 结果质量：只有 Redfish 指纹确认的地址才作为 iBMC 返回，端口开放但非 BMC 的丢弃。
"""

from __future__ import annotations

import asyncio
import ipaddress
from typing import Any, Optional

import httpx

from .. import config, credentials
from .deep import deep_probe
from .fingerprint import _PROBE_PORTS, identify_vendor_with_creds, probe_redfish
_MIN_PREFIX = 20
_FALLBACK_PORTS = (443, 623)

_BAD_TARGET_MSG = (
    "无法解析扫描目标「{target}」：请填写网段（如 192.168.10.0/24）、单个 IP"
    "（如 192.168.10.44，也可直接粘 https://192.168.10.44/）或 IP 范围"
)


def normalize_target_text(text: Any) -> str:
    """把用户粘进来的目标写法归一成 ``ipaddress`` 能解析的形式。

    现场最常见的就是从浏览器地址栏复制来的 BMC 网址
    （``https://192.168.10.44/``，带 scheme、可能带端口和路径）。原样丢给
    ``ipaddress`` 只会抛一句 "does not appear to be an IPv4 or IPv6
    network"，整个批量扫描一起失败，看不出真正原因。
    """
    if text is None:
        return ""
    s = str(text).strip().strip("'\"").strip()
    if not s:
        return ""
    if "://" in s:                       # https://192.168.10.44/ → 192.168.10.44/
        s = s.split("://", 1)[1]
    s = s.strip()
    head, sep, rest = s.partition("/")
    # "/24" 是 CIDR 前缀要留下；"/redfish/v1/" 之类是路径，丢掉
    if sep and rest and not (rest.isdigit() and int(rest) <= 128):
        s = head
    else:
        s = s.rstrip("/")
    if s.startswith("["):                # IPv6 [fe80::1]:443 → fe80::1
        end = s.find("]")
        if end > 0:
            s = s[1:end]
    elif s.count(":") == 1:              # IPv4:443 → 192.168.10.44（IPv6 多冒号不动）
        s = s.split(":", 1)[0]
    return s.strip()


def _parse_network(text: str) -> Any:
    """解析网段/单个 IP；裸 IP 归一到 /32（或 /128），解析失败给出可读错误。"""
    try:
        return ipaddress.ip_network(text, strict=False)
    except ValueError as exc:
        raise ValueError(_BAD_TARGET_MSG.format(target=text)) from exc


def _parse_address(text: str) -> Any:
    try:
        return ipaddress.ip_address(text)
    except ValueError as exc:
        raise ValueError(_BAD_TARGET_MSG.format(target=text)) from exc


def expand_targets(
    mode: str = "cidr",
    cidr: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    limit: Optional[int] = None,
) -> list[str]:
    """把扫描目标展开为主机地址列表。参数非法时抛 ValueError（API 转 400）。"""
    limit = limit or config.MAX_SCAN_HOSTS
    cidr = normalize_target_text(cidr)
    start = normalize_target_text(start)
    end = normalize_target_text(end)

    if mode == "range" or (start and end):
        if not (start and end):
            raise ValueError("地址范围模式需同时提供 start 与 end")
        first = _parse_address(start)
        last = _parse_address(end)
        if first.version != last.version:
            raise ValueError("start 与 end 必须为同一 IP 版本")
        count = int(last) - int(first) + 1
        if count <= 0:
            raise ValueError("end 必须大于等于 start")
        if count > limit:
            raise ValueError(f"地址范围过大（{count} 个），单次上限 {limit} 个")
        return [str(ipaddress.ip_address(int(first) + i)) for i in range(count)]

    if not cidr:
        raise ValueError("网段模式需提供 cidr")
    network = _parse_network(cidr)
    if network.prefixlen < _MIN_PREFIX:
        raise ValueError(f"网段过大，请使用 /{_MIN_PREFIX} 或更小的范围（当前 /{network.prefixlen}）")
    hosts = [str(ip) for ip in network.hosts()]
    if len(hosts) > limit:
        raise ValueError(f"网段包含 {len(hosts)} 台主机，超过单次上限 {limit}")
    return hosts


async def _tcp_open(host: str, port: int, timeout: float) -> bool:
    try:
        fut = asyncio.open_connection(host, port)
        reader, writer = await asyncio.wait_for(fut, timeout=timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001 - 关闭异常无需处理
            pass
        return True
    except Exception:  # noqa: BLE001 - 连接失败即端口未开
        return False


async def scan(
    mode: str = "cidr",
    cidr: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    ports: Optional[list[int]] = None,
    timeout: float = 1.0,
    resolve_vendor: bool = True,
) -> list[dict[str, Any]]:
    """扫描并只返回确认的 iBMC：{host, vendor, open_ports, redfish}。

    resolve_vendor=True 时，对指纹无法确定厂商（generic）的目标，用各厂商默认
    凭据登录后读取 Systems/<id> 补充识别真实厂商与账号，结果写入 cred_hint，
    供入库时自动填充正确的 vendor 与用户名。
    """
    probe_ports = list(ports or _FALLBACK_PORTS)
    hosts = expand_targets(mode, cidr, start, end)
    return await probe_hosts(hosts, probe_ports=probe_ports, timeout=timeout,
                             resolve_vendor=resolve_vendor)


def expand_batch(targets: list[dict[str, Any]],
                 limit: Optional[int] = None) -> list[str]:
    """把**多个**扫描目标展开成去重的主机地址列表。

    ``targets`` 每项形如 ``{"mode": "cidr", "cidr": "192.168.1.0/24"}`` 或
    ``{"mode": "range", "start": "...", "end": "..."}``；``mode`` 缺省时按
    带了哪个字段推断。地址也接受从浏览器地址栏直接复制来的 BMC 网址
    （``https://192.168.10.44/``，自动剥掉 scheme/端口/路径）。总量受
    ``MAX_SCAN_HOSTS`` 限制，超限抛 ValueError（API 转 400）——批量扫描
    最容易犯的错就是把整个 10.0.0.0/8 扫进去，把带外网打满。
    """
    limit = limit or config.MAX_SCAN_HOSTS
    out: list[str] = []
    seen: set[str] = set()
    for spec in targets or []:
        if not isinstance(spec, dict):
            continue
        mode = str(spec.get("mode") or "").strip().lower()
        cidr = normalize_target_text(spec.get("cidr"))
        start = normalize_target_text(spec.get("start"))
        end = normalize_target_text(spec.get("end"))
        if not mode:
            mode = "range" if (start and end) else "cidr"
        # 什么都没填的目标直接跳过：否则 expand_targets 会抛"需提供 cidr"，
        # 前端刚打开面板还没填内容时就报错，提示也不指向真正的原因
        if mode == "cidr" and not cidr:
            continue
        if mode == "range" and not (start and end):
            continue
        for host in expand_targets(mode, cidr or None, start or None, end or None,
                                   limit=limit):
            if host not in seen:
                seen.add(host)
                out.append(host)
    if len(out) > limit:
        raise ValueError(f"批量目标合计 {len(out)} 台主机，超过单次上限 {limit}")
    if not out:
        raise ValueError("没有可扫描的目标：请至少填写一个网段或 IP 范围")
    return out


async def probe_hosts(
    hosts: list[str],
    probe_ports: Optional[list[int]] = None,
    timeout: float = 1.0,
    resolve_vendor: bool = True,
    deep: bool = False,
    deep_timeout: float = 8.0,
    collect_inventory: bool = False,
) -> list[dict[str, Any]]:
    """对一批主机做 TCP 探测 + Redfish 指纹确认，只返回确认的 iBMC。

    ``deep=True`` 时对每台命中设备再做**深度探测**：用厂商默认凭据自动登录，
    登录成功后抓取电源/健康状态与机型配置摘要，结果写进 ``login`` / ``status``
    / ``config`` 三个键。地址探测与状态采集使用独立并发池，避免慢 BMC 阻塞
    后续地址；默认不读取完整库存，``collect_inventory=True`` 时才按需采集。
    """
    probe_ports = list(probe_ports or _FALLBACK_PORTS)
    # 控制并发，避免大网段一次性打满连接数
    probe_sem = asyncio.Semaphore(config.SCAN_CONCURRENCY)
    deep_sem = asyncio.Semaphore(config.SCAN_DEEP_CONCURRENCY)

    # 候选凭据：浪潮→超聚变→华为（认证失败返回形态各异，逐一尝试）
    cred_pool = credentials.candidate_creds("generic")
    # 识别用超时：登录+读 Systems 比 TCP 探测慢，给足时间
    identify_timeout = max(timeout, 6.0)
    # 指纹探测超时：TLS 握手 + 服务根响应，老版本 BMC 可能超过 1 秒
    fingerprint_timeout = max(timeout, 3.0)

    async with httpx.AsyncClient(
        verify=False, timeout=fingerprint_timeout, trust_env=False,
        limits=httpx.Limits(max_connections=config.SCAN_CONCURRENCY,
                            max_keepalive_connections=config.SCAN_CONCURRENCY),
    ) as client:
        async def probe_one(host: str) -> Optional[dict[str, Any]]:
            async with probe_sem:
                budget = timeout * len(probe_ports) + fingerprint_timeout * len(_PROBE_PORTS)
                if resolve_vendor and cred_pool:
                    budget += identify_timeout
                try:
                    return await asyncio.wait_for(
                        discover_one(host, client), timeout=max(budget, 0.1),
                    )
                except asyncio.TimeoutError:
                    return None

        async def discover_one(host: str, client: httpx.AsyncClient) -> Optional[dict[str, Any]]:
            opened = [p for p in probe_ports if await _tcp_open(host, p, timeout)]
            if not opened:
                return None
            fingerprint = await probe_redfish(host, fingerprint_timeout, client=client)
            if not fingerprint:
                return None
            result = {
                "host": host,
                "vendor": fingerprint["vendor"],
                "open_ports": opened,
                "redfish": fingerprint,
            }
            # 指纹未识别出厂商时，带默认凭据登录后补充识别
            if resolve_vendor and result["vendor"] == "generic" and cred_pool:
                rf_port = fingerprint.get("port") or (443 if 443 in opened else opened[0])
                ident = await identify_vendor_with_creds(
                    host, identify_timeout, cred_pool, port=rf_port,
                )
                if ident:
                    result["vendor"] = ident["vendor"]
                    result["redfish"] = {
                        **fingerprint,
                        "vendor": ident["vendor"],
                        "vendor_text": ident.get("vendor_text") or fingerprint.get("vendor_text"),
                        "product": ident.get("product") or fingerprint.get("product"),
                    }
                    result["cred_hint"] = {
                        "username": ident.get("username") or "",
                        "model": ident.get("model") or "",
                        "serial": ident.get("serial") or "",
                        "port": rf_port,
                    }
            return result

        async def enrich_one(result: dict[str, Any]) -> dict[str, Any]:
            if not deep:
                return result
            async with deep_sem:
                rf_port = (result.get("cred_hint") or {}).get("port") or \
                    (result.get("redfish") or {}).get("port") or \
                    (443 if 443 in result["open_ports"] else result["open_ports"][0])
                result.update(await deep_probe(
                    result["host"], result["vendor"], rf_port,
                    timeout=deep_timeout, collect_inventory=collect_inventory,
                ))
                result["login_ok"] = bool((result.get("login") or {}).get("ok"))
                return result

        found = [result for result in await asyncio.gather(
            *(probe_one(host) for host in hosts),
        ) if result]
        return list(await asyncio.gather(*(enrich_one(result) for result in found)))


async def scan_batch(
    targets: list[dict[str, Any]],
    ports: Optional[list[int]] = None,
    timeout: float = 1.0,
    resolve_vendor: bool = True,
    deep: bool = True,
    deep_timeout: float = 8.0,
    collect_inventory: bool = False,
) -> list[dict[str, Any]]:
    """**批量**扫描：多个网段/范围一次扫完，命中设备自动登录并抓状态与配置。

    与 ``scan`` 的差别只在两点：目标可以是多个（``expand_batch``），以及
    ``deep=True`` 时每台命中设备都会用厂商默认凭据自动登录、抓电源/健康状态
    与机型配置摘要——现场要的"自动扫描识别 + 状态与配置抓取 + 默认密码自动
    登录匹配"就是这一步。
    """
    probe_ports = list(ports or _FALLBACK_PORTS)
    hosts = expand_batch(targets)
    return await probe_hosts(hosts, probe_ports=probe_ports, timeout=timeout,
                             resolve_vendor=resolve_vendor, deep=deep,
                             deep_timeout=deep_timeout,
                             collect_inventory=collect_inventory)
