"""结构化分区定义 → 各安装器分区语法渲染。

前端「安装镜像方案」里的分区表是一份**中立定义**::

    {
      "method": "structured",           # automatic | structured
      "disks": ["sda"],                 # 参与分区的磁盘
      "wipe": true,                     # 是否清空旧分区表（clearpart --all --initlabel）
      "partitions": [
        {"mount": "/boot", "size_mb": 1024, "fstype": "xfs",  "kind": "part"},
        {"mount": "swap",  "size_mb": 4096, "fstype": "swap", "kind": "part"},
        {"mount": "/",     "size_mb": 0,    "fstype": "xfs",  "kind": "part"},   # 0 = 占满剩余
        {"mount": "/var",  "size_mb": 20480,"fstype": "xfs",  "kind": "logvol", "vg": "vg0"},
      ]
    }

``size_mb`` 为 0 或 ``grow`` 表示"占满剩余空间"。LVM 用 ``kind="logvol"``
+ ``vg``（同 vg 的分区会被渲染成 ``volgroup``），RAID 用 ``kind="raid"``
+ ``raid_level``。

五种目标格式各自渲染：

* kickstart：``clearpart`` + ``part``/``logvol``/``volgroup``/``raid``
* preseed：``partman-auto/method`` + ``partman-auto/expert_recipe``
* autoinstall：subiquity 的 ``storage: config:`` 结构化列表
* autounattend：``<DiskConfiguration>`` XML 片段
* autoyast：``<partitioning>`` XML 片段

设计取舍：不引入第三方依赖，纯字符串拼装，与 ``unattended.py`` 里现有模板的
风格一致；容量单位统一 MB，避免各格式的 GB/GiB/sector 换算分散在前端。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

# 分区类型
KIND_PART = "part"          # 标准分区
KIND_LOGVOL = "logvol"      # LVM 逻辑卷
KIND_RAID = "raid"          # 软件 RAID 成员
KIND_BTRFS = "btrfs"        # btrfs 子卷

VALID_KINDS = (KIND_PART, KIND_LOGVOL, KIND_RAID, KIND_BTRFS)

# 各安装器支持的文件系统（超出的在 validate 里报错，避免生成起不来的脚本）
_LINUX_FS = {
    "xfs", "ext4", "ext3", "ext2", "swap", "btrfs", "vfat", "efi", "biosboot",
    "lvmpv",
}
_WINDOWS_FS = {"ntfs", "fat32", "reFS"}

# 常见挂载点 → kickstart/preseed 的默认文件系统
_DEFAULT_FS_BY_MOUNT = {
    "/boot": "xfs",
    "/boot/efi": "efi",
    "/efi": "efi",
    "swap": "swap",
    "/": "xfs",
}


@dataclass
class PartitionPart:
    """一个分区定义（中立形式）。"""

    mount: str = "/"
    size_mb: int = 0                 # 0 = 占满剩余
    fstype: str = ""
    kind: str = KIND_PART
    vg: str = ""                     # LVM 卷组名
    raid_level: str = ""             # raid1 / raid5 / raid10 ...
    grow: bool = False

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "PartitionPart":
        raw = raw or {}
        mount = str(raw.get("mount") or raw.get("mountpoint") or "/").strip() or "/"
        size_raw = raw.get("size_mb", raw.get("size", 0))
        size_mb = _as_mb(size_raw)
        grow = bool(raw.get("grow")) or size_mb == 0
        kind = str(raw.get("kind") or KIND_PART).strip().lower()
        if kind not in VALID_KINDS:
            kind = KIND_PART
        return cls(
            mount=mount,
            size_mb=size_mb,
            fstype=str(raw.get("fstype") or raw.get("fs") or "").strip(),
            kind=kind,
            vg=str(raw.get("vg") or raw.get("volgroup") or "").strip(),
            raid_level=str(raw.get("raid_level") or "").strip().lower(),
            grow=grow,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "mount": self.mount,
            "size_mb": self.size_mb,
            "fstype": self.fstype,
            "kind": self.kind,
            "vg": self.vg,
            "raid_level": self.raid_level,
            "grow": self.grow,
        }

    def resolved_fstype(self) -> str:
        return self.fstype or _DEFAULT_FS_BY_MOUNT.get(self.mount, "xfs")


@dataclass
class PartitionPlan:
    """整机分区方案（中立形式）。"""

    method: str = "automatic"         # automatic | structured
    disks: list[str] = field(default_factory=list)
    wipe: bool = True
    partitions: list[PartitionPart] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    # ---------- 构造 ----------

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "PartitionPlan":
        data = data or {}
        method = str(data.get("method") or "automatic").strip().lower()
        if method not in ("automatic", "structured", "custom", "lvm"):
            method = "structured" if data.get("partitions") else "automatic"
        disks = [str(d).strip() for d in (data.get("disks") or []) if str(d).strip()]
        partitions = [
            PartitionPart.from_dict(p)
            for p in (data.get("partitions") or [])
            if isinstance(p, dict)
        ]
        return cls(
            method=method,
            disks=disks,
            wipe=bool(data.get("wipe", True)),
            partitions=partitions,
            raw=dict(data),
        )

    # ---------- 派生 ----------

    @property
    def is_structured(self) -> bool:
        return self.method == "structured" and bool(self.partitions)

    def primary_disk(self, fallback: str = "sda") -> str:
        return (self.disks or [fallback])[0]

    def _disk_arg(self) -> str:
        return ",".join(self.disks) if self.disks else ""

    def grow_partitions(self) -> list[PartitionPart]:
        return [p for p in self.partitions if p.grow]

    def fixed_size_total(self) -> int:
        return sum(p.size_mb for p in self.partitions if not p.grow)

    # ---------- 校验 ----------

    def validate(self) -> list[str]:
        """返回错误列表；空列表表示通过。"""
        errors: list[str] = []
        if not self.is_structured:
            return errors
        if len(self.grow_partitions()) > 1:
            errors.append("只能有一个分区占满剩余空间（size 留空或 0）")
        seen: set[str] = set()
        for idx, part in enumerate(self.partitions, 1):
            label = part.mount or f"第 {idx} 个分区"
            if part.mount in seen and part.kind != KIND_LOGVOL:
                errors.append(f"挂载点 {label} 重复定义")
            seen.add(part.mount)
            fs = part.resolved_fstype()
            if part.mount.lower() in ("c:", "system reserved", "windows") or part.mount.upper() == "C":
                continue
            if fs not in _LINUX_FS and fs.lower() not in _WINDOWS_FS:
                errors.append(f"{label} 的文件系统 {fs} 不受支持")
            if part.size_mb < 0:
                errors.append(f"{label} 的容量不能为负")
            if part.kind == KIND_LOGVOL and not part.vg:
                errors.append(f"{label} 是 LVM 逻辑卷，必须指定卷组名（vg）")
            if part.kind == KIND_RAID and not part.raid_level:
                errors.append(f"{label} 是 RAID 成员，必须指定 raid_level")
            if part.mount == "/boot/efi" and not part.size_mb:
                errors.append("/boot/efi 需要指定容量（通常 512MB）")
        if not self.disks:
            errors.append("structured 分区必须指定至少一块磁盘（如 sda）")
        return errors


# ============================ kickstart ============================

def render_kickstart(plan: PartitionPlan) -> str:
    """RHEL 系 kickstart 分区指令（含 clearpart）。

    ``logvol`` 会先输出同卷组的 ``volgroup``，``raid`` 输出 ``raid <name>
    --level=<l> --device=<disk> <part...>``，顺序保持用户定义顺序。
    """
    if not plan.is_structured:
        return ""
    lines: list[str] = []
    disks = plan._disk_arg()
    if plan.wipe:
        lines.append(f"clearpart --all --initlabel{(' --drives=' + disks) if disks else ''}")
    else:
        lines.append("clearpart --none --initlabel")

    vg_done: set[str] = set()
    for part in plan.partitions:
        fs = part.resolved_fstype()
        if part.kind == KIND_LOGVOL:
            if part.vg and part.vg not in vg_done:
                # 卷组占满所在磁盘剩余空间；成员分区由后续 logvol 瓜分
                lines.append(f"part pv.01 --fstype=lvmpv --size=1 --grow"
                             f"{(' --ondisk=' + plan.primary_disk()) if plan.disks else ''}")
                lines.append(f"volgroup {part.vg} pv.01")
                vg_done.add(part.vg)
            size = "--size=1 --grow" if part.grow else f"--size={part.size_mb}"
            name = part.mount.lstrip("/").replace("/", "-") or "root"
            lines.append(f"logvol {part.mount} --fstype={fs} --name={name}"
                         f" --vgname={part.vg} {size}")
            continue

        if part.kind == KIND_RAID:
            size = "--size=1 --grow" if part.grow else f"--size={part.size_mb}"
            members = " ".join(plan.disks) or plan.primary_disk()
            level = part.raid_level or "raid1"
            lines.append(f"raid {part.mount} --device={plan.primary_disk()}"
                         f" --level={level} --fstype={fs} {size}")
            lines.append(f"# RAID 成员盘：{members}")
            continue

        if part.kind == KIND_BTRFS:
            size = "--size=1 --grow" if part.grow else f"--size={part.size_mb}"
            subvol = part.mount.lstrip("/") or "root"
            lines.append(f"part btrfs.{subvol} --fstype=btrfs --size={part.size_mb or 1}"
                         f"{' --grow' if part.grow else ''}"
                         f"{(' --ondisk=' + plan.primary_disk()) if plan.disks else ''}")
            lines.append(f"btrfs {part.mount} --subvol --name={subvol} btrfs.{subvol}")
            continue

        size = "--size=1 --grow" if part.grow else f"--size={part.size_mb}"
        ondisk = f" --ondisk={plan.primary_disk()}" if plan.disks else ""
        lines.append(f"part {part.mount} --fstype={fs} {size}{ondisk}")
    return "\n".join(lines)


# ============================ preseed ============================

def render_preseed(plan: PartitionPlan) -> dict[str, str]:
    """Debian/Ubuntu preseed 的 partman 指令。

    返回 ``{"method": ..., "recipe": ...}``：``method`` 填
    ``d-i partman-auto/method``，``recipe`` 是 ``partman-auto/expert_recipe``
    的多行内容（含尾部 ``.`` 结束标记）。
    """
    if not plan.is_structured:
        return {}
    has_lvm = any(p.kind == KIND_LOGVOL for p in plan.partitions)
    has_raid = any(p.kind == KIND_RAID for p in plan.partitions)
    if has_raid:
        method = "raid"
    elif has_lvm:
        method = "lvm"
    else:
        method = "regular"

    blocks: list[str] = []
    for part in plan.partitions:
        fs = part.resolved_fstype()
        if part.grow or not part.size_mb:
            # max 用一个足够大的数（partman 文档写法），表示"用尽剩余空间"
            size_line = f"{max(part.size_mb, 1)} 10000 1000000000 {fs}"
        else:
            size_line = f"{part.size_mb} {part.size_mb} {part.size_mb} {fs}"
        method_line = "method{ lvm }" if part.kind == KIND_LOGVOL else "method{ format }"
        vg_line = f"vg_name{{ {part.vg or 'vg0'} }} " if part.kind == KIND_LOGVOL else ""
        blocks.append(
            f"              {size_line} \\\n"
            f"                      {method_line} format{{ }} \\\n"
            f"                      use_filesystem{{ }} filesystem{{ {fs} }} \\\n"
            f"                      {vg_line}mountpoint{{ {part.mount} }} \\\n"
            f"                      ."
        )

    recipe = (
        "d-i partman-auto/expert_recipe string \\\n"
        "      boot-root :: \\\n"
        + " \\\n".join(blocks)
        + "\n"
    )
    return {"method": method, "recipe": recipe}


def render_preseed_lines(plan: PartitionPlan) -> list[str]:
    """preseed 分区相关的完整行序列（含 method / confirm 开关）。"""
    rendered = render_preseed(plan)
    if not rendered:
        return []
    return [
        f"d-i partman-auto/method string {rendered['method']}",
        rendered["recipe"],
        "d-i partman-auto/choose_recipe select expert_recipe",
        "d-i partman-partitioning/confirm_write_new_label boolean true",
        "d-i partman/choose_partition select finish",
        "d-i partman/confirm boolean true",
        "d-i partman/confirm_nooverwrite boolean true",
    ]


# ============================ autoinstall ============================

def render_autoinstall(plan: PartitionPlan) -> str:
    """Ubuntu subiquity 的 ``storage: config:`` 结构化列表。

    ``config`` 必须是**列表**，每项一个 dict，条目之间用 ``device`` /
    ``volume`` 引用前面的 ``id``（这是 subiquity 唯一认的写法）。
    早年这里用 ``disk: sda`` 且把每个分区的键平铺在同一层级，YAML 解析出来
    是字典（还是重复键），subiquity 遍历 ``config`` 时拿到字符串键，现场报
    ``finish: subiquity/apply_autoinstall_config: string indices must be
    integers`` 并掉进调试 shell——即「PXE 引导 Ubuntu Server 24.04 后
    没有自动安装」的那类崩溃。
    """
    if not plan.is_structured:
        return ""
    disk = plan.primary_disk()
    disk_path = f"/dev/{disk}"
    disk_id = f"disk-{_ident(disk)}"

    lines: list[str] = ["  storage:", "    config:"]
    lines += _yaml_list_item({
        "id": disk_id,
        "type": "disk",
        "ptable": "gpt",
        "path": disk_path,
        "wipe": "superblock-recursive",
        "preserve": False,
        "grub_device": True,
    }, 6)

    # ---- 固件无关的引导分区 ----
    # GPT + BIOS：GRUB 的 core.img 无处嵌入，必须有 1MB 的 bios_grub 分区，
    # 否则存储建好后 curtin curthooks 在「get system bootloader / 安装引导器」
    # 直接失败并掉进调试 shell（现场表现：装到最后一超报错）。
    # GPT + UEFI：必须有 ESP。种子是静态下发的，没法按机器固件现算，
    # 所以两个都放上——BIOS 机多一个 512MB ESP 无害，UEFI 机则直接可用。
    number = 1
    has_esp = any(
        p.mount.strip().lower() in ("/boot/efi", "/efi")
        or p.resolved_fstype() in ("efi", "vfat")
        for p in plan.partitions
    )
    lines += _yaml_list_item({
        "id": "part-bios", "type": "partition", "device": disk_id,
        "number": number, "size": 1048576, "wipe": "superblock",
        "preserve": False, "grub_device": False, "flag": "bios_grub",
    }, 6)
    number += 1
    if not has_esp:
        lines += _yaml_list_item({
            "id": "part-esp", "type": "partition", "device": disk_id,
            "number": number, "size": 536870912, "wipe": "superblock",
            "preserve": False, "grub_device": False, "flag": "boot",
        }, 6)
        lines += _yaml_list_item({
            "id": "fmt-esp", "type": "format", "fstype": "fat32",
            "volume": "part-esp",
        }, 6)
        lines += _yaml_list_item({
            "id": "mount-esp", "type": "mount", "device": "fmt-esp",
            "path": "/boot/efi",
        }, 6)
        number += 1

    for idx, part in enumerate(plan.partitions):
        part_id = f"part{idx + 1}"
        fmt_id = f"fmt{idx + 1}"
        mnt_id = f"mnt{idx + 1}"
        grow = bool(part.grow or not part.size_mb)
        entry: dict[str, Any] = {
            "id": part_id,
            "type": "partition",
            "device": disk_id,
            "number": number,
            # subiquity 的 size 用字节；-1 = 占满剩余
            "size": -1 if grow else int(part.size_mb) * 1024 * 1024,
            "wipe": "superblock",
            "preserve": False,
        }
        number += 1
        fstype = part.resolved_fstype()
        if part.kind == KIND_LOGVOL:
            entry["type"] = "lvm_partition"
            entry["volgroup"] = part.vg or "vg0"
        elif part.kind == KIND_RAID:
            entry["type"] = "raid"
            entry["raidlevel"] = part.raid_level or "raid1"
            entry["devices"] = [disk_id]
        else:
            entry["fstype"] = fstype
            if part.mount.lower() in ("/boot/efi", "/efi") or fstype in ("efi", "vfat"):
                entry["flag"] = "boot"
        lines += _yaml_list_item(entry, 6)

        # 逻辑卷：卷组 + 逻辑卷，格式化与挂载都落在逻辑卷上
        if part.kind == KIND_LOGVOL:
            vg = part.vg or "vg0"
            # 卷组 id 用卷组名本身：lvm_partition 的 volgroup 字段按 id 解析
            vg_id = _ident(vg)
            lines += _yaml_list_item({
                "id": vg_id, "type": "lvm_volgroup", "name": vg,
                "devices": [part_id],
            }, 6)
            lines += _yaml_list_item({
                "id": fmt_id, "type": "lvm_logical_volume", "volgroup": vg_id,
                "name": part.mount.strip("/") or "root",
                "size": -1 if grow else int(part.size_mb) * 1024 * 1024,
            }, 6)
            lines += _yaml_list_item({
                "id": mnt_id, "type": "format", "fstype": fstype, "volume": fmt_id,
            }, 6)
            lines += _yaml_list_item({
                "id": f"mount-{mnt_id}", "type": "mount",
                "device": mnt_id, "path": part.mount,
            }, 6)
            continue

        lines += _yaml_list_item({
            "id": fmt_id, "type": "format", "fstype": fstype, "volume": part_id,
        }, 6)
        # swap 只格式化不挂载
        if part.mount.strip().lower() != "swap":
            lines += _yaml_list_item({
                "id": f"mount-{mnt_id}", "type": "mount",
                "device": fmt_id, "path": part.mount,
            }, 6)
    return "\n".join(lines)


def _ident(text: str) -> str:
    """subiquity 的 id 只允许小写字母/数字/-/_。"""
    return re.sub(r"[^a-z0-9_-]+", "-", (text or "").strip().lower()).strip("-") or "d0"


def _yaml_list_item(data: dict[str, Any], indent: int) -> list[str]:
    """把一个 dict 输出成 YAML **列表项**（首行 ``- ``，其余键对齐）。"""
    pad = " " * indent
    out: list[str] = []
    for pos, (key, value) in enumerate(data.items()):
        prefix = f"{pad}- " if pos == 0 else f"{pad}  "
        if isinstance(value, list):
            out.append(f"{prefix}{key}:")
            for item in value:
                out.append(f"{pad}    - {item}")
        elif isinstance(value, bool):
            out.append(f"{prefix}{key}: {'true' if value else 'false'}")
        else:
            out.append(f"{prefix}{key}: {value}")
    return out


def _yaml_dump(data: dict[str, Any], indent: int = 0) -> list[str]:
    """极简 YAML 输出（只用到标量与列表，避免引入 pyyaml）。"""
    pad = " " * indent
    out: list[str] = []
    for key, value in data.items():
        if isinstance(value, list):
            out.append(f"{pad}{key}:")
            for item in value:
                out.append(f"{pad}  - {item}")
        else:
            out.append(f"{pad}{key}: {value}")
    return out


# ============================ autounattend ============================

def render_autounattend(plan: PartitionPlan) -> str:
    """Windows AutoUnattend 的 ``<DiskConfiguration>`` 片段。"""
    if not plan.is_structured:
        return ""
    disk_id = 0
    lines: list[str] = [
        f'      <DiskConfiguration>',
        f'        <Disk wcm:action="add">',
        f'          <DiskID>{disk_id}</DiskID>',
        f'          <WillWipeDisk>{"true" if plan.wipe else "false"}</WillWipeDisk>',
        f'          <CreatePartitions>',
    ]
    order = 1
    for part in plan.partitions:
        size = part.size_mb * 1024 * 1024 if part.size_mb else None
        lines.append(f'            <CreatePartition wcm:action="add">')
        lines.append(f'              <Order>{order}</Order>')
        if size is None:
            lines.append('              <Extend>true</Extend>')
        else:
            lines.append(f'              <Size>{size}</Size>')
        lines.append(f'              <Type>{"EFI" if "efi" in part.mount.lower() else "Primary"}'
                     f'</Type>')
        lines.append(f'            </CreatePartition>')
        order += 1
    lines.append('          </CreatePartitions>')
    lines.append('          <ModifyPartitions>')
    order = 1
    for part in plan.partitions:
        fs = part.resolved_fstype()
        fs_xml = {"ntfs": "NTFS", "fat32": "Fat32", "refs": "ReFS"}.get(fs.lower(), "NTFS")
        lines.append(f'            <ModifyPartition wcm:action="add">')
        lines.append(f'              <Order>{order}</Order>')
        lines.append(f'              <PartitionID>{order}</PartitionID>')
        lines.append(f'              <Format>{fs_xml}</Format>')
        if part.mount.upper() in ("C", "C:", "/"):
            lines.append('              <Letter>C</Letter>')
        elif part.mount.upper() in ("SYSTEM RESERVED", "SYSTEM"):
            lines.append('              <Letter>S</Letter>')
        lines.append(f'            </ModifyPartition>')
        order += 1
    lines.append('          </ModifyPartitions>')
    lines.append('        </Disk>')
    lines.append('      </DiskConfiguration>')
    return "\n".join(lines)


# ============================ autoyast ============================

def render_autoyast(plan: PartitionPlan) -> str:
    """SUSE AutoYaST 的 ``<partitioning>`` 片段。"""
    if not plan.is_structured:
        return ""
    disk = plan.primary_disk()
    lines: list[str] = ['  <partitioning config:type="list">', '    <drive>']
    lines.append(f'      <device>/dev/{disk}</device>')
    if plan.wipe:
        lines.append('      <initialize config:type="boolean">true</initialize>')
    lines.append('      <partitions config:type="list">')
    for part in plan.partitions:
        fs = part.resolved_fstype()
        lines.append('        <partition>')
        if part.kind == KIND_LOGVOL:
            lines.append('          <lvm_group>vg0</lvm_group>')
        if part.kind == KIND_RAID:
            lines.append(f'          <raid_type>{part.raid_level or "raid1"}</raid_type>')
        if part.mount.lower() == "swap":
            lines.append('          <format config:type="symbol">swap</format>')
            lines.append('          <mount>swap</mount>')
        else:
            lines.append(f'          <mount>{part.mount}</mount>')
            lines.append(f'          <format config:type="symbol">{fs}</format>')
        if part.size_mb:
            lines.append(f'          <size>{part.size_mb}MB</size>')
        else:
            lines.append('          <size>max</size>')
        lines.append('        </partition>')
    lines.append('      </partitions>')
    lines.append('    </drive>')
    lines.append('  </partitioning>')
    return "\n".join(lines)


# ============================ 入口 ============================

_DEFAULT_DISK = "sda"


def normalize(data: Optional[dict[str, Any]]) -> PartitionPlan:
    """把任意来源的 dict 归一成 PartitionPlan（容忍脏数据）。"""
    return PartitionPlan.from_dict(data)


def validate(data: Optional[dict[str, Any]]) -> list[str]:
    return normalize(data).validate()


def _as_mb(value: Any) -> int:
    """容量 → MB。支持 1024 / "1024" / "1G" / "512MiB" / "20GB"。"""
    if value in (None, "", "auto", "max", "grow"):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    text = str(value).strip().lower()
    if not text:
        return 0
    match = re.match(r"^(\d+(?:\.\d+)?)\s*([kmgt]?)(i?b?)$", text)
    if not match:
        digits = re.match(r"^(\d+)", text)
        return int(digits.group(1)) if digits else 0
    number = float(match.group(1))
    unit = match.group(2)
    factor = {"": 1, "k": 1 / 1024, "m": 1, "g": 1024, "t": 1024 * 1024}.get(unit, 1)
    return int(number * factor)
