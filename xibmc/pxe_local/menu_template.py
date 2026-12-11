"""PXE 菜单模板引擎：JSON 条目 → iPXE 脚本。

对应架构方案 Phase 2：把"手写 iPXE 脚本"升级为"模板 + 数据驱动渲染"。

模板数据结构::

    {
      "name": "默认多系统菜单",
      "description": "...",
      "is_default": true,
      "global_settings": {"menu-timeout": 30000, "default": "local", "title": "x_ibmc PXE Boot Menu"},
      "entries": [
        {"iso_id": 20, "label": "Ubuntu Server 24.04", "group": "-- Linux --",
         "answer_file": "", "kernel_args": "", "mode": "auto",
         "enabled": true, "order": 0},
        {"iso_id": null, "label": "Boot from local disk", "group": "",
         "builtin": "local", "enabled": true, "order": 1}
      ]
    }

条目只与 ISO 关联：``iso_id``（引导哪个镜像）+ ``answer_file``（无人值守脚本，
留空按家族/版本自动猜）+ ``mode``（auto/manual）+ ``kernel_args``（额外内核参数）
+ ``group`` / ``label`` / ``enabled`` / ``order``（引导顺序）。装机方案在 ISO 级
绑定（配置 → 装机方案），不挂在条目上。

渲染流程：
1. 从 entries 展开为菜单项（跳过 enabled=false，按 order 排序）；
2. 每条 entry 绑定 iso_id → 查 ISOCatalog 得家族/版本/文件名；
3. 引导行委托 ``nbx.boot_lines`` 生成（与经典菜单同一套直启逻辑）；
4. per-client URL 解析由调用方注入 media_base_url 完成；
5. CP437 ASCII 校验复用 menu.find_non_ascii_display_lines。

设计取舍：不直接 import menu.default_menu，避免循环依赖；引导行的生成逻辑
在这里按 strategy 重新实现，但与 menu._build_boot_lines 保持一致。
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

from .. import storage
from . import image_versions, iso_catalog, menu as menu_mod

log = logging.getLogger("xibmc.pxe_local.menu_template")

# 内置（不绑定 ISO）的菜单项
BUILTIN_LOCAL = "local"
BUILTIN_SHELL = "shell"

# 分组标签（与 menu.default_menu 的 FAMILY_GAP 保持一致）
GROUP_LINUX = "-- Linux --"
GROUP_RHEL = "-- RHEL Family --"
GROUP_DEBIAN = "-- Debian --"
GROUP_WINDOWS = "-- Windows --"
GROUP_TOOLS = "-- Tools --"

_GROUP_BY_FAMILY: dict[str, str] = {
    "ubuntu": GROUP_LINUX,
    "ubuntu-desktop": GROUP_LINUX,
    "centos": GROUP_RHEL,
    "centos-desktop": GROUP_RHEL,
    "rocky": GROUP_RHEL,
    "rocky-desktop": GROUP_RHEL,
    "alma": GROUP_RHEL,
    "alma-desktop": GROUP_RHEL,
    "openeuler": GROUP_RHEL,
    "kylin": GROUP_RHEL,
    "fedora": GROUP_RHEL,
    "opensuse": GROUP_RHEL,
    "debian": GROUP_DEBIAN,
    "debian-desktop": GROUP_DEBIAN,
    "windows": GROUP_WINDOWS,
    "windows-server": GROUP_WINDOWS,
    "windows-desktop": GROUP_WINDOWS,
    "esxi": GROUP_TOOLS,
}

DEFAULT_GLOBAL_SETTINGS: dict[str, Any] = {
    "menu-timeout": 30000,
    "default": "local",
    "title": "x_ibmc PXE Boot Menu",
    # 是否为每个安装条目再生成一条「交互式安装」：内核/安装源与无人值守条目
    # 完全一致，只去掉应答文件参数，机器停在各系统自己的安装页面（Ubuntu
    # subiquity / anaconda 图形页 / ESXi weasel / Windows Setup）。
    # 2026-11-13 现场：模板菜单里一条 manual 都没有，Ubuntu 系列因此
    # 「没有自己的安装页面」可去。
    "interactive": True,
}

# 条目的安装模式：auto = 无人值守（带应答文件）；manual = 交互式（去应答文件）
MODE_AUTO = "auto"
MODE_MANUAL = "manual"

# 交互式孪生条目的标签后缀（iPXE 控制台是 CP437，标签保持 ASCII）
MANUAL_LABEL_SUFFIX = " (manual install)"

_SAFE_IDENT = re.compile(r"[^a-z0-9_-]+")


def _normalize_mode(value: Any) -> str:
    """条目安装模式归一：只认 auto / manual，其它值（含空）一律 auto。

    ``manual`` = 交互式安装：内核与安装源和无人值守条目完全一致，只去掉应答
    文件参数，机器停在该系统自己的安装页面。2026-11-13 现场模板菜单里没有
    这种条目，Ubuntu 系列因此「没有自己的安装页面」可去。
    """
    text = str(value or "").strip().lower()
    return MODE_MANUAL if text in (MODE_MANUAL, "manual", "interactive") else MODE_AUTO


def _slug(text: str, fallback: str = "entry") -> str:
    """把任意标签转成 iPXE 合法的 target 标识（小写字母/数字/-/_）。"""
    slug = _SAFE_IDENT.sub("-", (text or "").strip().lower()).strip("-")
    return slug or fallback


def _shell_single_quote(value: str) -> str:
    """iPXE 脚本里对标签做单引号包裹，避免空格/特殊字符断裂。"""
    return "'" + str(value).replace("'", "'\\''") + "'"


def _seed_structure_error(name: str) -> str:
    """无人值守脚本结构检查：autoinstall 的 ``storage.config`` 必须是 YAML **列表**。

    不引 pyyaml（项目刻意避免）：直接看 ``config:`` 之后同块内第一行是否以
    ``- `` 开头。现场教训：磁盘上的 ``ubuntu-24.04-user-data`` 把每个分区的键
    平铺在同一层级，YAML 解析出来是字典（还是重复键），subiquity 遍历 config
    时拿到字符串键，报 ``finish: subiquity/apply_autoinstall_config: string
    indices must be integers`` 并掉进调试 shell——PXE 引导 Ubuntu Server
    24.04 后「没有自动安装」就是这么来的。
    """
    from .service import UNATTENDED_ROOT
    path = UNATTENDED_ROOT / name
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for index, line in enumerate(lines):
        if line.strip() != "config:":
            continue
        base = len(line) - len(line.lstrip())
        for nxt in lines[index + 1:]:
            if not nxt.strip():
                continue
            indent = len(nxt) - len(nxt.lstrip())
            if indent <= base:
                break                       # 已经出了 config 块
            if not nxt.lstrip().startswith("- "):
                return (f"{name} 的 storage.config 写成了字典而不是列表"
                        f"（每项要以 `- ` 开头，条目间用 device/volume 引用）；"
                        f"subiquity 会报 string indices must be integers")
            break
    return ""


class MenuTemplateEngine:
    """菜单模板：CRUD + 渲染 + 校验。"""

    def __init__(self) -> None:
        self._catalog = iso_catalog.ISOCatalog()

    # ---------- CRUD ----------

    def _decorate(self, tpl: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        """给 API 输出补上解析后的 ``entries`` / ``global_settings``。

        库里存的是 ``entries_json`` / ``global_settings_json`` 字符串，
        前端（菜单构建器）直接读 ``entries`` / ``global_settings``；
        只返回原始字段会让「编辑模板」拿到空条目。
        """
        if not tpl:
            return tpl
        out = dict(tpl)
        try:
            out["entries"] = json.loads(tpl.get("entries_json") or "[]")
        except json.JSONDecodeError:
            out["entries"] = []
        try:
            out["global_settings"] = json.loads(tpl.get("global_settings_json") or "{}")
        except json.JSONDecodeError:
            out["global_settings"] = {}
        return out

    def list_templates(self) -> list[dict[str, Any]]:
        return [self._decorate(t) for t in storage.list_pxe_menu_templates()]

    def get(self, tpl_id: int) -> Optional[dict[str, Any]]:
        return self._decorate(storage.get_pxe_menu_template(tpl_id))

    def get_default(self) -> Optional[dict[str, Any]]:
        return storage.get_default_pxe_menu_template()

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        entries = self._normalize_entries(data.get("entries") or [])
        settings = {**DEFAULT_GLOBAL_SETTINGS, **(data.get("global_settings") or {})}
        tpl_id = storage.insert_pxe_menu_template({
            "name": self._unique_name(str(data.get("name") or "").strip() or "未命名菜单"),
            "description": str(data.get("description") or ""),
            "is_default": bool(data.get("is_default")),
            "entries_json": json.dumps(entries, ensure_ascii=False),
            "global_settings_json": json.dumps(settings, ensure_ascii=False),
        })
        rec = self.get(tpl_id)
        assert rec is not None
        return rec

    def _unique_name(self, name: str) -> str:
        """模板名唯一：重名时自动追加 -2、-3 … 后缀。"""
        existing = {t["name"] for t in self.list_templates()}
        if name not in existing:
            return name
        for i in range(2, 1000):
            candidate = f"{name}-{i}"
            if candidate not in existing:
                return candidate
        return f"{name}-{len(existing) + 1}"

    def update(self, tpl_id: int, data: dict[str, Any]) -> Optional[dict[str, Any]]:
        if self.get(tpl_id) is None:
            return None
        fields: dict[str, Any] = {}
        if "name" in data:
            fields["name"] = str(data.get("name") or "").strip() or "未命名菜单"
        if "description" in data:
            fields["description"] = str(data.get("description") or "")
        if "is_default" in data:
            fields["is_default"] = 1 if data.get("is_default") else 0
        if "entries" in data:
            fields["entries_json"] = json.dumps(
                self._normalize_entries(data.get("entries") or []), ensure_ascii=False
            )
        if "global_settings" in data:
            fields["global_settings_json"] = json.dumps(
                {**DEFAULT_GLOBAL_SETTINGS, **(data.get("global_settings") or {})},
                ensure_ascii=False,
            )
        if not fields:
            return self.get(tpl_id)
        storage.update_pxe_menu_template(tpl_id, fields)
        return self.get(tpl_id)

    def delete(self, tpl_id: int) -> bool:
        return storage.delete_pxe_menu_template(tpl_id)

    def sync_entries_from_catalog(self, tpl_id: int) -> Optional[dict[str, Any]]:
        """按当前 ISO 目录重建模板的条目列表（保留模板本身的其它设置）。

        "为所有的 ISO 建立引导菜单"的入口：模板条目是存在库里的快照，
        新导入的 ISO 不会自己冒出来，手工在构建器里一条条加既慢又容易漏。
        这里按 ready 的 ISO 全量重建条目，并**保留使用者在构建器里调过的**
        内核参数 / 应答文件 / 启用状态（按 iso_id 匹配）。

        返回更新后的模板；模板不存在时返回 None。
        """
        tpl = self.get(tpl_id)
        if tpl is None:
            return None
        old_entries = {int(e["iso_id"]): e for e in (tpl.get("entries") or [])
                       if e.get("iso_id")}
        entries: list[dict[str, Any]] = [
            {"ident": "local", "label": "Boot from local disk", "group": "",
             "builtin": BUILTIN_LOCAL, "enabled": True, "order": 0},
            {"ident": "shell", "label": "iPXE shell", "group": "",
             "builtin": BUILTIN_SHELL, "enabled": True, "order": 1},
        ]
        order = 2
        for rec in self._catalog.ready_isos():
            prev = old_entries.get(rec.id) or {}
            entries.append({
                "ident": _slug(f"install-{rec.display_name or rec.filename}",
                               f"install-{rec.id}"),
                "label": rec.display_name or rec.filename,
                "group": _GROUP_BY_FAMILY.get(rec.os_family, GROUP_LINUX),
                "iso_id": rec.id,
                "enabled": bool(prev.get("enabled", True)),
                "order": order,
                # 保留使用者显式配过的项；没配过就是空，由渲染层按家族自动推
                "kernel_args": (prev.get("kernel_args") or ""),
                "answer_file": (prev.get("answer_file") or ""),
                "mode": _normalize_mode(prev.get("mode")),
            })
            order += 1
        return self.update(tpl_id, {"entries": entries})

    # ---------- 条目规范化与校验 ----------

    def _normalize_entries(self, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """补全 order、生成 ident、过滤明显非法的条目。"""
        out: list[dict[str, Any]] = []
        used_idents: set[str] = set()
        for idx, raw in enumerate(entries):
            if not isinstance(raw, dict):
                continue
            label = str(raw.get("label") or "").strip()
            builtin = str(raw.get("builtin") or "")
            iso_id = raw.get("iso_id")
            if not label and not builtin:
                continue
            if not label:
                label = BUILTIN_LOCAL if builtin == BUILTIN_LOCAL else builtin or f"entry-{idx}"
            ident = str(raw.get("ident") or "").strip() or _slug(label, f"entry-{idx}")
            base_ident = ident
            suffix = 2
            while ident in used_idents:
                ident = f"{base_ident}-{suffix}"
                suffix += 1
            used_idents.add(ident)
            out.append({
                "ident": ident,
                "label": label,
                "group": str(raw.get("group") or ""),
                "iso_id": int(iso_id) if iso_id else None,
                "builtin": builtin or None,
                # 无人值守脚本：留空 = 按 ISO 的家族/版本自动猜，非空 = 显式指定
                # （构建器里每条目自己选，优先于自动猜测）
                "answer_file": str(raw.get("answer_file") or "").strip(),
                # 安装模式：auto（无人值守）/ manual（交互式，去应答文件参数）
                "mode": _normalize_mode(raw.get("mode")),
                # 额外内核参数（引导自定义）
                "kernel_args": str(raw.get("kernel_args") or ""),
                # install_ks 是 per-client 内部通道（render_client_install 传
                # /pxe/ks?mac= 这类按机器渲染的地址），构建器不暴露、不同步
                "enabled": bool(raw.get("enabled", True)),
                "order": int(raw.get("order") if raw.get("order") is not None else idx),
            })
            if str(raw.get("install_ks") or "").strip():
                out[-1]["install_ks"] = str(raw.get("install_ks") or "").strip()
        out.sort(key=lambda e: e["order"])
        return out

    def validate(self, entries: list[dict[str, Any]]) -> list[str]:
        """返回错误列表；空列表表示通过。"""
        errors: list[str] = []
        catalog_ids = {r.id for r in self._catalog.list_isos()}
        for idx, entry in enumerate(entries or []):
            if not isinstance(entry, dict):
                errors.append(f"第 {idx + 1} 条不是有效对象")
                continue
            label = str(entry.get("label") or "").strip()
            if not label:
                errors.append(f"第 {idx + 1} 条缺少标签")
            iso_id = entry.get("iso_id")
            if iso_id:
                try:
                    iso_id_int = int(iso_id)
                except (TypeError, ValueError):
                    errors.append(f"「{label}」的 iso_id 不是数字")
                    continue
                if iso_id_int not in catalog_ids:
                    errors.append(f"「{label}」引用的 ISO（id={iso_id_int}）不存在")
            # 无人值守脚本：显式指定了就必须真的存在，否则菜单下发后客户端取 404
            answer_file = str(entry.get("answer_file") or "").strip()
            if answer_file:
                from .service import UNATTENDED_ROOT
                available = ({p.name for p in UNATTENDED_ROOT.iterdir() if p.is_file()}
                             if UNATTENDED_ROOT.is_dir() else set())
                if answer_file not in available:
                    errors.append(
                        f"「{label}」的无人值守脚本 {answer_file} 不存在"
                        f"（可用：{'、'.join(sorted(available)) or '无'}）"
                    )
                else:
                    problem = _seed_structure_error(answer_file)
                    if problem:
                        errors.append(f"「{label}」的无人值守脚本 {problem}")
            # 安装模式：交互式条目不该再挂应答文件（否则 manual 失效，
            # 现场表现是"选了交互式还是自动装完了"）
            if _normalize_mode(entry.get("mode")) == MODE_MANUAL:
                if str(entry.get("answer_file") or "").strip():
                    errors.append(f"「{label}」是交互式安装，不能再指定无人值守脚本")
        return errors

    # ---------- 渲染 ----------

    def render(self, tpl_id: int, media_base_url: str,
               nfs: Optional[dict[str, Any]] = None) -> str:
        """把模板渲染为 iPXE 脚本。"""
        tpl = self.get(tpl_id)
        if tpl is None:
            raise KeyError(f"菜单模板不存在: {tpl_id}")
        return self.render_data(tpl, media_base_url, nfs=nfs)

    def render_data(self, tpl: dict[str, Any], media_base_url: str,
                    nfs: Optional[dict[str, Any]] = None) -> str:
        try:
            entries = json.loads(tpl.get("entries_json") or "[]")
        except json.JSONDecodeError:
            entries = []
        try:
            settings = json.loads(tpl.get("global_settings_json") or "{}")
        except json.JSONDecodeError:
            settings = {}
        settings = {**DEFAULT_GLOBAL_SETTINGS, **settings}

        base = (media_base_url or "").rstrip("/")
        img = f"{base}/pxe/images"
        ua = f"{base}/pxe/unattended"
        server_ip = base.split("//")[-1].split(":")[0]
        nfs_info = nfs or {}
        nfs_host = str(nfs_info.get("host") or "")
        nfs_exports = nfs_info.get("exports") or {}

        # 分组保序：按条目首次出现的顺序输出 --gap
        grouped: dict[str, list[dict[str, Any]]] = {}
        order_keys: list[str] = []
        for entry in entries:
            if not entry.get("enabled", True):
                continue
            group = entry.get("group") or ""
            if group not in grouped:
                grouped[group] = []
                order_keys.append(group)
            grouped[group].append(entry)

        # 交互式安装条目：每个 auto 条目后面跟一条 manual 孪生条目——内核与
        # 安装源完全相同，只去掉应答文件参数，机器停在该系统自己的安装页面
        # （Ubuntu subiquity / anaconda 图形页 / ESXi weasel / Windows Setup）。
        # 2026-11-13 现场模板菜单里一条都没有，Ubuntu 系列因此"没有自己的
        # 安装页面"可去；global_settings.interactive=False 可整体关掉。
        if settings.get("interactive", True):
            for group in list(order_keys):
                twins: list[dict[str, Any]] = []
                for entry in grouped[group]:
                    if entry.get("builtin") in (BUILTIN_LOCAL, BUILTIN_SHELL):
                        continue
                    if _normalize_mode(entry.get("mode")) != MODE_AUTO:
                        continue
                    twin = dict(entry)
                    twin["ident"] = f"{entry['ident']}-manual"
                    twin["label"] = f"{entry.get('label') or entry['ident']}{MANUAL_LABEL_SUFFIX}"
                    twin["mode"] = MODE_MANUAL
                    # 孪生条目不继承显式应答文件，否则 manual 失效
                    twin["answer_file"] = ""
                    twins.append(twin)
                grouped[group].extend(twins)

        # 默认项：install / first = 第一个安装条目（启动即自动装机）；
        # local = 本地磁盘；也可以直接写某个条目 ident
        wanted = str(settings.get("default", "install") or "install").strip()
        first_ident = ""
        for group in order_keys:
            for entry in grouped[group]:
                if entry.get("builtin") in (BUILTIN_LOCAL, BUILTIN_SHELL):
                    continue
                first_ident = entry["ident"]
                break
            if first_ident:
                break
        if wanted in ("install", "first", "auto", ""):
            default_ident = first_ident or "local"
        elif wanted == "local":
            default_ident = "local"
        else:
            default_ident = wanted

        lines = [
            "#!ipxe",
            f"# x_ibmc PXE 菜单模板：{tpl.get('name', '')}",
            "# 由模板引擎渲染生成；可在「PXE → 菜单构建器」中编辑",
            "",
            f"set menu-timeout {settings.get('menu-timeout', 30000)}",
            f"set default {default_ident}",
            "",
            ":menu",
            f"menu {_shell_single_quote(settings.get('title', 'x_ibmc PXE Boot Menu'))}",
        ]

        # ---- 菜单项声明 ----
        for group in order_keys:
            items = grouped[group]
            if group:
                lines.append(f"item --gap {_shell_single_quote(group)}")
            for entry in items:
                lines.append(f"item {entry['ident']} {_shell_single_quote(entry['label'])}")

        lines += [
            "",
            f"choose --default ${{default}} --timeout ${{menu-timeout}} target || goto local",
            "goto ${target}",
            "",
        ]

        # ---- 内置项 ----
        lines += [
            ":local",
            "echo Handing control back to firmware, booting from local disk...",
            "exit 1",
            "",
            ":shell",
            "echo iPXE shell - type 'exit' to return to the menu",
            "shell",
            "goto menu",
            "",
        ]

        # ---- 各条目引导代码 ----
        for group in order_keys:
            for entry in grouped[group]:
                # local / shell 已由上方内置段生成，避免重复定义标签
                if entry.get("builtin") in (BUILTIN_LOCAL, BUILTIN_SHELL):
                    continue
                lines.append(f":{entry['ident']}")
                lines += self._build_entry_lines(entry, img, ua, server_ip, base,
                                                 nfs_host=nfs_host,
                                                 nfs_exports=nfs_exports)

        lines += [
            ":failed",
            "echo Boot failed - returning to the menu in 10 seconds",
            "sleep 10",
            "goto menu",
            "",
        ]
        return "\n".join(lines)

    def render_entries(self, entries: list[dict[str, Any]],
                       global_settings: dict[str, Any] | None = None,
                       media_base_url: str = "",
                       nfs: Optional[dict[str, Any]] = None) -> str:
        """把内存中的条目直接渲染成 iPXE 脚本（不落库，构建器实时预览用）。

        与 ``render()`` 的差别：不读库，条目与全局设置由调用方现给；
        内部仍走 ``_normalize_entries``，保证预览与保存后下发的内容一致
        （ident 生成、order 排序、answer_file 归一化都在这一步做）。
        """
        tpl = {
            "name": "preview",
            "entries_json": json.dumps(
                self._normalize_entries(entries or []), ensure_ascii=False),
            "global_settings_json": json.dumps(
                {**DEFAULT_GLOBAL_SETTINGS, **(global_settings or {})},
                ensure_ascii=False),
        }
        return self.render_data(tpl, media_base_url, nfs=nfs)

    def render_client_iso(self, iso_id: int, media_base_url: str,
                          kernel_args: str = "",
                          nfs: Optional[dict[str, Any]] = None) -> str:
        """单 ISO 直启菜单（Phase 3 per-client 绑定用）。

        绑定了 ISO 的客户端 PXE 启动后跳过菜单选择直接引导，适合批量装机；
        超时未启动时仍回退本地磁盘。渲染复用 render_data 的全部 strategy 逻辑。
        """
        rec = self._catalog.get(int(iso_id))
        if rec is None:
            raise KeyError(f"ISO 不存在: {iso_id}")
        entry = {
            "ident": "install",
            "label": rec.display_name or rec.filename,
            "iso_id": rec.id,
            "kernel_args": str(kernel_args or ""),
            "enabled": True,
            "order": 0,
        }
        tpl = {
            "name": f"client-iso-{rec.id}",
            "entries_json": json.dumps([entry], ensure_ascii=False),
            "global_settings_json": json.dumps({
                "menu-timeout": 5000,
                "default": "install",
                "title": f"Auto install: {entry['label']}",
            }, ensure_ascii=False),
        }
        return self.render_data(tpl, media_base_url, nfs=nfs)

    def render_client_install(self, iso_id: int, media_base_url: str,
                              ks_url: str = "", kernel_args: str = "",
                              nfs: Optional[dict[str, Any]] = None) -> str:
        """无人值守装机直启菜单（Phase B 批量装机用）。

        与 ``render_client_iso`` 的区别：kernel 行额外带上应答文件参数
        （``inst.ks=<url> inst.ks.sendmac inst.ks.sendsn``），让 anaconda
        主动来要 kickstart，并按序列号渲染出该机器专属的
        hostname / 静态 IP / RAID %pre / 装机完成回调。

        ``ks_url`` 传空时退化成普通直启（等价 render_client_iso）。
        """
        rec = self._catalog.get(int(iso_id))
        if rec is None:
            raise KeyError(f"ISO 不存在: {iso_id}")
        entry = {
            "ident": "install",
            "label": rec.display_name or rec.filename,
            "iso_id": rec.id,
            "install_ks": str(ks_url or ""),
            "kernel_args": str(kernel_args or ""),
            "enabled": True,
            "order": 0,
        }
        tpl = {
            "name": f"client-install-{rec.id}",
            "entries_json": json.dumps([entry], ensure_ascii=False),
            "global_settings_json": json.dumps({
                "menu-timeout": 5000,
                "default": "install",
                "title": f"Unattended install: {entry['label']}",
            }, ensure_ascii=False),
        }
        return self.render_data(tpl, media_base_url, nfs=nfs)

    def _build_entry_lines(self, entry: dict[str, Any], img: str, ua: str,
                           server_ip: str, base: str,
                           nfs_host: str = "",
                           nfs_exports: Optional[dict[str, str]] = None) -> list[str]:
        """按条目类型生成引导代码行（直启架构：全部走 eiso 按需读）。

        ``nfs_host`` / ``nfs_exports`` 已无实际作用——NFS 挂载 squashfs 的
        老链路随整盘解包一起删掉了，参数保留只为兼容既有调用方。

        家族分支全部委托给 ``nbx.boot_lines``：三条菜单链路（经典菜单、
        模板构建器、grub.cfg）因此产出**同一套**直启逻辑，不会各漂各的。
        """
        from . import eiso, nbx

        nfs_exports = nfs_exports or {}
        builtin = entry.get("builtin")
        if builtin in (BUILTIN_LOCAL, BUILTIN_SHELL):
            return []  # 已在上方内置段生成

        label = str(entry.get("label") or entry.get("ident") or "")
        iso_id = entry.get("iso_id")
        rec = self._catalog.get(int(iso_id)) if iso_id else None
        # manual = 交互式安装：内核/安装源与无人值守条目完全一致，只去掉应答
        # 文件参数，机器停在各系统自己的安装页面（subiquity / anaconda 图形页 /
        # ESXi weasel / Windows Setup）。
        manual = _normalize_mode(entry.get("mode")) == MODE_MANUAL
        # 无人值守装机（Phase B）：应答文件地址 + 让 anaconda 上报序列号/网卡 MAC
        install_ks = "" if manual else (entry.get("install_ks") or "").strip()
        # os_key 决定应答文件的版本化命名（ubuntu-24.04-user-data），
        # 只按 ISO 记录的家族+版本推——条目与 ISO 一一对应，不做跨 ISO 猜
        os_key = image_versions.image_key(
            str(getattr(rec, "os_family", "") or ""),
            str(getattr(rec, "version", "") or ""))
        ua_file = "" if manual else self._entry_answer_file(entry, rec, os_key)
        extra_args = (entry.get("kernel_args") or "").strip()

        # 定位 ISO：条目只绑 iso_id，文件名以目录记录为准
        filename = str(getattr(rec, "filename", "") or "")
        ref = eiso.index().by_rel(filename) if filename else None
        if ref is None:
            return [
                f"echo ISO not found in catalog: {label}",
                "sleep 5",
                "goto menu",
                "",
            ]
        try:
            handle = eiso.index().open(str(ref.iso_id))
            probe = nbx.probe_iso(handle, filename)
        except Exception as exc:  # noqa: BLE001 - 探测失败给可读提示，别 500
            log.warning("条目 %s 探测 ISO 失败：%s", entry.get("ident"), exc)
            return [
                f"echo Cannot read {filename}: {exc}",
                "sleep 5",
                "goto menu",
                "",
            ]

        boot = nbx.BootEntry(
            ident=str(entry.get("ident") or ""),
            label=label,
            iso_id=str(ref.iso_id),
            iso_pmd5=ref.pmd5,
            iso_name=filename,
            os_family=str(getattr(rec, "os_family", "") or ""),
            # 装机条目的应答文件按机器渲染（/pxe/ks?mac=...），优先于静态文件
            answer_file=(install_ks or ua_file),
            manual=manual,
            extra_args=extra_args,
            # 目录里记的 size_bytes 优先（登记时的权威值），索引用的是扫描期 stat
            iso_size=int(getattr(rec, "size_bytes", 0)
                         or getattr(ref, "size", 0) or 0),
        )
        lines = [f"echo Loading {label} (direct ISO)..."]
        lines += nbx.boot_lines(base, ua, boot, probe)
        return lines

    def _entry_answer_file(self, entry: dict[str, Any], rec: Any,
                           os_key: str) -> str:
        """条目用的无人值守应答文件名。

        优先级：
        1. 构建器里显式选的 ``answer_file``；
        2. 按 ISO 的家族/版本猜静态文件（``ubuntu-24.04-user-data`` / ``centos.ks``）。

        装机方案不走这里：方案在 ISO 级绑定（配置 → 装机方案），渲染产物按
        版本化命名落 unattended 目录，由第 2 级自动命中。
        """
        explicit = str(entry.get("answer_file") or "").strip()
        if explicit:
            return explicit
        family = image_versions.os_type_of(os_key) if os_key else ""
        return self._guess_unattended(family, os_key,
                                      str(getattr(rec, "version", "") or "") or "") or ""

    def _guess_unattended(self, os_family: str, os_key: str = "",
                          version: str = "") -> Optional[str]:
        """按 OS 家族 / 镜像版本挑选无人值守应答文件名。

        版本化命名优先（``ubuntu-24.04-user-data`` / ``ubuntu-user-data``，
        即「装机方案 → 生成的安装脚本 → 写入 unattended 目录」按镜像版本
        写出的产物），找不到再退回家族默认（``user-data`` / ``centos.ks``）——
        与 ``menu._guess_unattended`` 的版本化优先策略一致。否则模板菜单只会
        引用家族默认文件，按方案渲染出来的应答文件永远没人用。
        """
        # 桌面版优先用自己的应答文件（里面带桌面元包），别和服务器版抢 user-data
        family = os_family if os_family in ("ubuntu-desktop", "debian-desktop") else (
            iso_catalog._FAMILY_ALIASES.get(os_family, os_family))
        prefs = {
            "ubuntu": ("user-data", "autoinstall.yaml"),
            "ubuntu-desktop": ("ubuntu-desktop-user-data", "user-data", "autoinstall.yaml"),
            "centos": ("centos.ks", "ks.cfg", "anaconda-ks.cfg"),
            "rocky": ("rocky.ks", "ks.cfg"),
            "alma": ("alma.ks", "ks.cfg"),
            "openeuler": ("openeuler.ks", "ks.cfg"),
            "kylin": ("kylin.ks", "ks.cfg"),
            "fedora": ("fedora.ks", "ks.cfg"),
            # 与 menu._guess_unattended、seed_answer_files.py 保持同一套命名
            "opensuse": ("autoyast.xml", "autoinst.xml", "autoinst.yaml"),
            "sles": ("autoyast.xml", "autoinst.xml"),
            "debian": ("preseed.cfg", "debian.cfg"),
            "debian-desktop": ("debian-desktop.preseed.cfg", "preseed.cfg"),
            # ESXi 的 ks 是 VMware weasel 脚本，与 RHEL 的 ks.cfg 同名不同物
            "esxi": ("ks.cfg", "esxi.ks", "kickstart.ks"),
            "windows": ("windows-autounattend.xml", "autounattend.xml", "unattend.xml"),
            "windows-server": ("windows-autounattend.xml", "autounattend.xml", "unattend.xml"),
            "windows-desktop": ("autounattend.xml", "unattend.xml"),
        }.get(family, ())
        from .service import UNATTENDED_ROOT
        if not UNATTENDED_ROOT.is_dir():
            return None
        available = {p.name for p in UNATTENDED_ROOT.iterdir() if p.is_file()}
        key = (os_key or "").strip().strip("/")
        stems = [f"{key}-{version}" if version else "", key]
        for stem in stems:
            if not stem:
                continue
            for name in prefs:
                for cand in (f"{stem}-{name}", f"{stem}.{name}"):
                    if cand in available:
                        return cand
        for name in prefs:
            if name in available:
                return name
        return None

    # ---------- 便捷：从当前 ISO 目录生成默认模板 ----------

    def build_default_template(self, name: str = "默认多系统菜单") -> dict[str, Any]:
        """按当前 ready 的 ISO 自动生成一份默认模板条目。"""
        entries: list[dict[str, Any]] = [
            {"ident": "local", "label": "Boot from local disk", "group": "",
             "builtin": BUILTIN_LOCAL, "enabled": True, "order": 0},
            {"ident": "shell", "label": "iPXE shell", "group": "",
             "builtin": BUILTIN_SHELL, "enabled": True, "order": 1},
        ]
        order = 2
        for rec in self._catalog.ready_isos():
            entries.append({
                "ident": _slug(f"install-{rec.display_name or rec.filename}", f"install-{rec.id}"),
                "label": rec.display_name or rec.filename,
                "group": _GROUP_BY_FAMILY.get(rec.os_family, GROUP_LINUX),
                "iso_id": rec.id,
                "enabled": True,
                "mode": MODE_AUTO,
                "order": order,
            })
            order += 1
        return self.create({
            "name": name,
            "description": "按 ISO 目录自动生成",
            "is_default": True,
            "entries": entries,
            "global_settings": dict(DEFAULT_GLOBAL_SETTINGS),
        })
