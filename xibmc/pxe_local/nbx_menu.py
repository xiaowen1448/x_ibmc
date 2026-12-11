"""netboot.xyz 风格的 iPXE 菜单渲染器。

形态对齐上游 netboot.xyz（https://github.com/netbootxyz/netboot.xyz）：

- ``#!ipxe`` 开头 + OS 名/URL 注释头；
- 启动即做架构探测（``cpuid --ext 29 && set arch x86_64 || set arch i386``）；
- 层级菜单：``:main_menu`` → ``:linux_menu`` → 各发行版条目；
- 每个子菜单结尾用 ``:xxx_exit`` + ``clear menu`` + ``exit 0`` 把控制权
  交回调用方，错误用 ``:error`` 提示后回主菜单；
- 变量用 iPXE 运行期形式 ``${var}``（区别于 Jinja 的 ``{{ var }}``）；
- 菜单文本**只用 ASCII**（iPXE 控制台是 CP437，中文会乱码），中文说明
  全部写在 ``#`` 注释里。

本模块只负责"菜单 + 条目 → iPXE 脚本"，引导行委托 ``nbx.boot_lines``
生成（与经典菜单同一套直启逻辑），因此**两种菜单形态共享同一套引导代码**。

单机装机（"一台电脑"）通过 ``bind_ident`` 实现：给这台机器的 MAC 绑定
一个条目后，渲染结果**不再显示菜单**，直接进该条目的引导行，上电即装。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable, Optional

log = logging.getLogger("xibmc.pxe_local.nbx_menu")

#: 上游 netboot.xyz 菜单地址（chain 过去用；留空表示不提供该入口）
UPSTREAM_MENU_URL = "https://boot.netboot.xyz/menu.ipxe"

#: 发行版分组 → 菜单标题（ASCII；iPXE 控制台不支持中文）
#: key 是 os_family（小写），未列出的家族归到 "Other"。
_GROUP_TITLES: dict[str, str] = {
    "ubuntu": "Ubuntu",
    "ubuntu-desktop": "Ubuntu Desktop",
    "debian": "Debian",
    "debian-desktop": "Debian Desktop",
    "centos": "CentOS",
    "rocky": "Rocky Linux",
    "alma": "AlmaLinux",
    "openeuler": "openEuler",
    "kylin": "Kylin",
    "fedora": "Fedora",
    "opensuse": "openSUSE",
    "sles": "SLES",
    "esxi": "VMware ESXi",
    "windows": "Windows",
    "windows-server": "Windows Server",
    "windows-desktop": "Windows Desktop",
}
_GROUP_ORDER: tuple[str, ...] = tuple(_GROUP_TITLES)
_OTHER_GROUP = "Other"


def group_title(family: str) -> str:
    """os_family → 分组菜单标题（ASCII）。"""
    return _GROUP_TITLES.get((family or "").strip().lower(), _OTHER_GROUP)


def _slug(text: str) -> str:
    """把任意文本转成 iPXE 标签安全的标识（只留字母数字与 -_）。"""
    raw = re.sub(r"[^0-9A-Za-z._-]+", "-", str(text or "")).strip("-._")
    return raw[:48]


def _unique_ident(ident: str, used: set[str]) -> str:
    """ident 去重：iPXE 的 :label 同名会互相覆盖，后一个把前一个顶掉。"""
    if ident not in used:
        used.add(ident)
        return ident
    index = 2
    while f"{ident}-{index}" in used:
        index += 1
    unique = f"{ident}-{index}"
    used.add(unique)
    return unique


def entry_boot_lines(base_url: str, ua_base: str, entry: dict[str, Any]) -> list[str]:
    """一个菜单条目 → iPXE 引导行（委托 ``nbx.boot_lines``）。

    ``entry`` 需要带 ``iso_id``/``iso_pmd5``/``os_family``/``answer_file``/
    ``manual``/``extra_args``/``iso_size``，以及可选的 ``probe``
    （``nbx.IsoProbe`` 或其 dict 形式；缺省时现场探测）。
    """
    from . import eiso, nbx

    iso_id = str(entry.get("iso_id") or "")
    iso_pmd5 = str(entry.get("iso_pmd5") or "")
    boot = nbx.BootEntry(
        ident=str(entry.get("ident") or "entry"),
        label=str(entry.get("label") or ""),
        iso_id=iso_id,
        iso_pmd5=iso_pmd5,
        iso_name=str(entry.get("iso_name") or ""),
        os_family=str(entry.get("os_family") or ""),
        answer_file=str(entry.get("answer_file") or ""),
        manual=bool(entry.get("manual")),
        extra_args=str(entry.get("extra_args") or ""),
        iso_size=int(entry.get("iso_size") or 0),
    )
    probe = entry.get("probe")
    if not isinstance(probe, nbx.IsoProbe):
        if isinstance(probe, dict):
            probe = nbx.IsoProbe(
                kernel=str(probe.get("kernel") or ""),
                initrd=str(probe.get("initrd") or ""),
                windows=dict(probe.get("windows") or {}),
                esxi=dict(probe.get("esxi") or {}),
                repo_ready=bool(probe.get("repo_ready")),
            )
        else:
            # 现场探测：ISO 目录里没有这条记录时给空 probe（引导行会走
            # "没有内核/initrd" 的提示分支，不会静默失败）
            try:
                ref = eiso.index().resolve(iso_id or iso_pmd5)
                handle = eiso.index().open(str(ref.iso_id))
                probe = nbx.probe_iso(handle, boot.iso_name)
            except Exception as exc:  # noqa: BLE001
                log.debug("条目 %s 探测失败：%s", boot.ident, exc)
                probe = nbx.IsoProbe()
    return nbx.boot_lines(base_url, ua_base, boot, probe)


# ------------------------- 菜单渲染 -------------------------

def _group_entries(entries: Iterable[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    """把条目按发行版分组，组序按 ``_GROUP_ORDER``，未列的家族垫底。"""
    buckets: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        title = group_title(str(entry.get("os_family") or ""))
        buckets.setdefault(title, []).append(entry)

    def _rank(item: tuple[str, list[dict[str, Any]]]) -> tuple[int, str]:
        title = item[0]
        try:
            return (_GROUP_ORDER.index(_title_to_family(title)), title.lower())
        except ValueError:
            return (len(_GROUP_ORDER), title.lower())

    return sorted(buckets.items(), key=_rank)


def _title_to_family(title: str) -> str:
    for family, name in _GROUP_TITLES.items():
        if name == title:
            return family
    return ""


def render_menu(entries: Iterable[dict[str, Any]], *, media_base_url: str,
                ua_base: str = "", title: str = "x_ibmc netboot.xyz menu",
                timeout_ms: int = 30000, default_ident: str = "local",
                upstream_url: str = "", bind_ident: str = "",
                extra_vars: Optional[dict[str, str]] = None) -> str:
    """渲染 netboot.xyz 风格的 iPXE 菜单脚本。

    Args:
        entries: 菜单条目（见 ``entry_boot_lines`` 的字段要求）。
        media_base_url: 本机对客户端公布的 HTTP 根（含端口）。
        ua_base: 无人值守文件目录的对外地址；缺省用 ``<base>/pxe/unattended``。
        title: 菜单标题（ASCII）。
        timeout_ms: 菜单超时；0 表示一直停着等选。
        default_ident: 超时默认项；``local`` 表示回本地盘启动。
        upstream_url: 上游 netboot.xyz 菜单地址；非空时菜单里多一项
            "Upstream netboot.xyz"（live 镜像/工具盘走那边）。
        bind_ident: 单机绑定——非空时**不渲染菜单**，直接渲染该条目的引导行。
        extra_vars: 额外的 iPXE 变量（``set key value``），渲染在头部。
    """
    base = (media_base_url or "").rstrip("/")
    ua = (ua_base or f"{base}/pxe/unattended").rstrip("/")
    items = [e for e in (entries or []) if e.get("enabled", True)]

    # ---------- 单机绑定：上电即装，不出菜单 ----------
    if bind_ident:
        target = next((e for e in items
                       if str(e.get("ident") or "") == str(bind_ident)), None)
        if target is None:
            log.warning("MAC 绑定的条目 %s 不在可用条目里，回落普通菜单", bind_ident)
        else:
            lines = [
                "#!ipxe",
                f"# {title} - single-machine install (bound to this client)",
                f"# bound entry: {bind_ident}",
                "",
                "echo Starting bound install: " + str(target.get("label") or bind_ident),
                "",
            ]
            lines += entry_boot_lines(base, ua, target)
            # 引导行里的错误分支统一 goto failed，这里补一个落到本地盘的分支，
            # 否则单机脚本会指向不存在的标签
            if not any(l.startswith(":failed") for l in lines):
                lines += [
                    ":failed",
                    "echo Bound install failed - booting from local disk",
                    "exit 1",
                    "",
                ]
            return "\n".join(lines).rstrip() + "\n"

    # ---------- 常规层级菜单 ----------
    used: set[str] = set()
    prepared: list[dict[str, Any]] = []
    for entry in items:
        ident = _unique_ident(_slug(entry.get("ident") or entry.get("label") or "entry"),
                              used)
        prepared.append({**entry, "ident": ident})

    groups = _group_entries(prepared)

    lines: list[str] = [
        "#!ipxe",
        f"# {title}",
        "# Generated by xibmc.pxe_local.nbx_menu (netboot.xyz style).",
        "# Menu text must stay ASCII: the iPXE console is CP437.",
        "",
        "# Architecture detection (netboot.xyz convention)",
        "cpuid --ext 29 && set arch x86_64 || set arch i386",
        f"set menu-timeout {int(timeout_ms)}",
        "set keep-san 0",
        "",
    ]
    for key, value in (extra_vars or {}).items():
        lines.append(f"set {key} {value}")
    if extra_vars:
        lines.append("")

    default = default_ident if any(e["ident"] == default_ident for e in prepared) else "local"
    lines += [
        f"set default {default}",
        "",
        ":main_menu",
        # ``:menu`` 别名：引导行里的错误分支统一写 ``goto menu``，
        # 经典扁平菜单的标签就叫 :menu，这里补一个别名让两种形态兼容
        ":menu",
        "goto main_menu",
        "",
        f"menu {title}",
        "item --gap        -- Operating systems --",
    ]

    # 每个发行版分组一个二级菜单项
    group_labels: list[tuple[str, str]] = []
    for gtitle, gentries in groups:
        label = _unique_ident(f"menu-{_slug(gtitle)}", used)
        group_labels.append((label, gtitle))
        lines.append(f"item {label:<{max(14, len(label) + 1)}}{gtitle} "
                     f"({len(gentries)})")

    lines += [
        "item --gap        -- Other --",
        "item local        Boot from local disk",
    ]
    if upstream_url:
        lines.append("item upstream     Upstream netboot.xyz (live images)")
    lines += [
        "item shell        iPXE shell",
        "",
        f"choose --default ${{default}} --timeout ${{menu-timeout}} target || goto local",
        "goto ${target}",
        "",
    ]

    # ---------- 二级菜单：某发行版下的全部条目 ----------
    for label, gtitle in group_labels:
        gentries = next(g[1] for g in groups if g[0] == gtitle)
        lines += [
            f":{label}",
            f"menu {gtitle}",
            "item --gap        -- Unattended install --",
        ]
        for entry in gentries:
            if entry.get("manual"):
                continue
            lines.append(f"item {entry['ident']:<{max(24, len(entry['ident']) + 1)}}"
                         f"{entry.get('label') or entry['ident']}")
        lines.append("item --gap        -- Interactive install --")
        for entry in gentries:
            if not entry.get("manual"):
                continue
            lines.append(f"item {entry['ident']:<{max(24, len(entry['ident']) + 1)}}"
                         f"{entry.get('label') or entry['ident']}")
        lines += [
            "item --gap        -- Navigation --",
            "item main_back    Back to main menu",
            "",
            f"choose target || goto {label}_exit",
            f"iseq ${{target}} main_back && goto main_menu ||",
            "goto ${target}",
            "",
            f":{label}_exit",
            "clear menu",
            "exit 0",
            "",
        ]

    # ---------- 内置项 ----------
    lines += [
        ":local",
        "echo Handing control back to firmware, booting from local disk...",
        "exit 1",
        "",
        ":shell",
        "echo iPXE shell - type 'exit' to return to the menu",
        "shell",
        "goto main_menu",
        "",
    ]
    if upstream_url:
        lines += [
            ":upstream",
            f"echo Chaining to upstream netboot.xyz menu: {upstream_url}",
            f"chain --autofree {upstream_url} || goto upstream_failed",
            "",
            ":upstream_failed",
            "echo Upstream netboot.xyz unreachable (needs internet access)",
            "echo returning to the local menu",
            "sleep 5",
            "goto main_menu",
            "",
        ]

    # ---------- 条目引导代码 ----------
    for entry in prepared:
        lines.append(f":{entry['ident']}")
        lines += entry_boot_lines(base, ua, entry)

    lines += [
        ":failed",
        "echo Boot failed - returning to the menu in 10 seconds",
        "sleep 10",
        "goto main_menu",
        "",
        ":error",
        "echo An error occurred, press any key to return to the menu",
        "prompt",
        "goto main_menu",
        "",
    ]
    return "\n".join(lines)


def find_non_ascii_display_lines(script: str) -> list[tuple[int, str, str]]:
    """找出会显示到屏幕却含非 ASCII 字符的菜单行（复用 menu 的实现）。

    iPXE 控制台是 CP437，UTF-8 中文会被逐字节解释成乱码。真正会渲染的
    指令只有 menu / item / echo / prompt / text；``#`` 注释不显示，允许中文。
    """
    from . import menu as menu_mod

    return menu_mod.find_non_ascii_display_lines(script)
