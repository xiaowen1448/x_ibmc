"""结构化分区定义 → 五种安装器分区语法渲染。"""

import pytest
import yaml

from xibmc import partition as P
from xibmc import unattended


def _plan(**kw):
    base = {
        "method": "structured",
        "disks": ["sda"],
        "wipe": True,
        "partitions": [
            {"mount": "/boot", "size_mb": 1024, "fstype": "xfs"},
            {"mount": "swap", "size_mb": 4096},
            {"mount": "/", "size_mb": 0},
        ],
    }
    base.update(kw)
    return P.normalize(base)


# ------------------------------------------------------------ 归一化与校验

def test_normalize_accepts_human_sizes():
    plan = P.normalize({"method": "structured", "disks": ["sdb"], "partitions": [
        {"mount": "/", "size": "20G"},
        {"mount": "/boot", "size": "512MiB"},
        {"mount": "swap", "size": "8G"},
    ]})
    sizes = {p.mount: p.size_mb for p in plan.partitions}
    assert sizes["/"] == 20480
    assert sizes["/boot"] == 512
    assert sizes["swap"] == 8192


def test_normalize_marks_zero_size_as_grow():
    plan = P.normalize({"method": "structured", "partitions": [
        {"mount": "/", "size_mb": 0},
    ]})
    assert plan.partitions[0].grow is True


def test_automatic_plan_is_not_structured():
    plan = P.normalize({"method": "automatic"})
    assert plan.is_structured is False


def test_validate_rejects_two_grow_partitions():
    plan = _plan(partitions=[
        {"mount": "/", "size_mb": 0},
        {"mount": "/home", "size_mb": 0},
    ])
    assert any("只能有一个" in e for e in plan.validate())


def test_validate_rejects_duplicate_mounts():
    plan = _plan(partitions=[
        {"mount": "/data", "size_mb": 1024},
        {"mount": "/data", "size_mb": 2048},
    ])
    assert any("重复定义" in e for e in plan.validate())


def test_validate_rejects_unknown_fs():
    plan = _plan(partitions=[{"mount": "/", "size_mb": 100, "fstype": "zfs"}])
    assert any("不受支持" in e for e in plan.validate())


def test_validate_rejects_logvol_without_vg():
    plan = _plan(partitions=[
        {"mount": "/", "size_mb": 100, "kind": "logvol"},
    ])
    assert any("卷组名" in e for e in plan.validate())


def test_validate_rejects_raid_without_level():
    plan = _plan(partitions=[
        {"mount": "/", "size_mb": 100, "kind": "raid"},
    ])
    assert any("raid_level" in e for e in plan.validate())


def test_validate_requires_disks():
    plan = _plan(disks=[])
    assert any("至少一块磁盘" in e for e in plan.validate())


def test_validate_ok_for_basic_plan():
    assert _plan().validate() == []


# ------------------------------------------------------------ kickstart

def test_kickstart_basic():
    text = P.render_kickstart(_plan())
    assert "clearpart --all --initlabel --drives=sda" in text
    assert "part /boot --fstype=xfs --size=1024 --ondisk=sda" in text
    assert "part swap --fstype=swap --size=4096 --ondisk=sda" in text
    assert "part / --fstype=xfs --size=1 --grow --ondisk=sda" in text


def test_kickstart_lvm_emits_volgroup():
    plan = _plan(partitions=[
        {"mount": "swap", "size_mb": 4096},
        {"mount": "/", "size_mb": 20480, "kind": "logvol", "vg": "vg0"},
        {"mount": "/var", "size_mb": 0, "kind": "logvol", "vg": "vg0"},
    ])
    text = P.render_kickstart(plan)
    assert "volgroup vg0 pv.01" in text
    assert text.count("volgroup vg0") == 1          # 卷组只声明一次
    assert "logvol / --fstype=xfs --name=root --vgname=vg0 --size=20480" in text
    assert "logvol /var --fstype=xfs --name=var --vgname=vg0 --size=1 --grow" in text


def test_kickstart_raid_member():
    plan = _plan(disks=["sda", "sdb"], partitions=[
        {"mount": "/", "size_mb": 0, "kind": "raid", "raid_level": "raid1"},
    ])
    text = P.render_kickstart(plan)
    assert "raid / --device=sda --level=raid1 --fstype=xfs --size=1 --grow" in text


def test_kickstart_no_wipe():
    plan = _plan(wipe=False)
    assert "clearpart --none --initlabel" in P.render_kickstart(plan)


def test_kickstart_empty_for_automatic():
    assert P.render_kickstart(P.normalize({"method": "automatic"})) == ""


# ------------------------------------------------------------ preseed

def test_preseed_regular_recipe():
    lines = P.render_preseed_lines(_plan())
    text = "\n".join(lines)
    assert "d-i partman-auto/method string regular" in text
    assert "d-i partman-auto/expert_recipe string" in text
    assert "mountpoint{ /boot }" in text
    assert "mountpoint{ / }" in text
    assert "10000 1000000000 xfs" in text            # 占满剩余的写法
    assert "d-i partman-auto/choose_recipe select expert_recipe" in text


def test_preseed_lvm_method():
    plan = _plan(partitions=[
        {"mount": "/", "size_mb": 20480, "kind": "logvol", "vg": "vg0"},
    ])
    rendered = P.render_preseed(plan)
    assert rendered["method"] == "lvm"
    assert "vg_name{ vg0 }" in rendered["recipe"]


def test_preseed_raid_method():
    plan = _plan(disks=["sda", "sdb"], partitions=[
        {"mount": "/", "size_mb": 20480, "kind": "raid", "raid_level": "raid1"},
    ])
    assert P.render_preseed(plan)["method"] == "raid"


def test_preseed_empty_for_automatic():
    assert P.render_preseed_lines(P.normalize({"method": "automatic"})) == []


# ------------------------------------------------------------ autoinstall

def test_autoinstall_storage_config():
    """``storage.config`` 必须是 YAML **列表**，条目间用 device/volume 引用。

    现场教训：早年把每个分区的键平铺在同一层级，YAML 解析出来是字典，
    subiquity 遍历 config 时拿到字符串键，报
    ``apply_autoinstall_config: string indices must be integers``
    并掉进调试 shell。
    """
    text = P.render_autoinstall(_plan())
    assert "  storage:" in text
    assert "    config:" in text
    # 列表项：首行带 "- "，后续键对齐
    assert "      - id: disk-sda" in text
    assert "        type: disk" in text
    assert "        path: /dev/sda" in text
    assert "      - id: part-bios" in text                # GPT+BIOS 必需
    assert "        flag: bios_grub" in text
    assert "      - id: part-esp" in text                 # UEFI 的 ESP
    assert "        path: /boot/efi" in text
    assert "      - id: part1" in text
    assert "        type: partition" in text
    assert "        device: disk-sda" in text
    assert "        size: 1073741824" in text            # 字节
    assert "        size: -1" in text                    # 占满剩余
    assert "      - id: fmt1" in text                    # 格式化 + 挂载成链
    assert "        type: format" in text
    assert "        volume: part1" in text
    assert "        type: mount" in text
    assert "        path: /boot" in text
    # 解析出来必须是 list[dict]，且引用都能解析
    doc = yaml.safe_load("autoinstall:\n  version: 1\n" + text)
    config = doc["autoinstall"]["storage"]["config"]
    assert isinstance(config, list) and config
    ids = {e["id"] for e in config}
    for entry in config:
        for key in ("device", "volume"):
            ref = entry.get(key)
            if ref:
                assert ref in ids, f"悬空引用 {key}={ref}"

    # GPT + BIOS 必须有 bios_grub，否则 curtin curthooks 装引导器时失败
    # （现场报 get system bootloader，掉进调试 shell）
    assert any(e.get("flag") == "bios_grub" for e in config)
    # 静态种子没法按机器固件现算，UEFI 的 ESP 也一并放上
    assert any(e.get("type") == "mount" and e.get("path") == "/boot/efi" for e in config)
    # 分区号必须唯一且从 1 连续，否则 curtin 建分区会乱序
    numbers = [e["number"] for e in config
               if e["type"] in ("partition", "lvm_partition", "raid")]
    assert numbers == list(range(1, len(numbers) + 1))


def test_autoinstall_esp_not_duplicated_when_plan_has_one():
    """方案里已经画了 ESP 就不要再自动加一个。"""
    plan = _plan(partitions=[
        {"mount": "/boot/efi", "size_mb": 512, "fstype": "efi", "kind": "part"},
        {"mount": "/", "size_mb": 0, "fstype": "xfs", "kind": "part"},
    ])
    doc = yaml.safe_load("autoinstall:\n  version: 1\n" + P.render_autoinstall(plan))
    config = doc["autoinstall"]["storage"]["config"]
    esp_mounts = [e for e in config if e.get("type") == "mount" and e.get("path") == "/boot/efi"]
    assert len(esp_mounts) == 1
    assert any(e.get("flag") == "bios_grub" for e in config)


def test_autoinstall_swap_has_no_mount_entry():
    """swap 只格式化不挂载（subiquity 不认 swap 的 mount 条目）。"""
    text = P.render_autoinstall(_plan())
    assert "path: swap" not in text
    assert "fstype: swap" in text


def test_autoinstall_lvm_partition():
    plan = _plan(partitions=[
        {"mount": "/", "size_mb": 20480, "kind": "logvol", "vg": "vg0"},
    ])
    text = P.render_autoinstall(plan)
    assert "type: lvm_partition" in text
    assert "volgroup: vg0" in text
    # 卷组 → 逻辑卷 → 格式化 → 挂载，引用都要能解析
    assert "type: lvm_volgroup" in text
    assert "type: lvm_logical_volume" in text
    doc = yaml.safe_load("autoinstall:\n  version: 1\n" + text)
    config = doc["autoinstall"]["storage"]["config"]
    assert isinstance(config, list)
    ids = {e["id"] for e in config}
    for entry in config:
        for key in ("device", "volume", "volgroup"):
            ref = entry.get(key)
            if ref:
                assert ref in ids, f"悬空引用 {key}={ref}"


def test_autoinstall_empty_for_automatic():
    assert P.render_autoinstall(P.normalize({"method": "automatic"})) == ""


# ------------------------------------------------------------ autounattend

def test_autounattend_disk_config():
    text = P.render_autounattend(_plan())
    assert "<DiskConfiguration>" in text
    assert "<WillWipeDisk>true</WillWipeDisk>" in text
    assert "<Size>1073741824</Size>" in text           # 1024MB → 字节
    assert "<Extend>true</Extend>" in text
    assert "<Letter>C</Letter>" in text
    assert "<Order>3</Order>" in text


def test_autounattend_empty_for_automatic():
    assert P.render_autounattend(P.normalize({"method": "automatic"})) == ""


# ------------------------------------------------------------ autoyast

def test_autoyast_partitioning():
    text = P.render_autoyast(_plan())
    assert '<partitioning config:type="list">' in text
    assert "<device>/dev/sda</device>" in text
    assert "<mount>/boot</mount>" in text
    assert "<size>1024MB</size>" in text
    assert "<size>max</size>" in text


def test_autoyast_empty_for_automatic():
    assert P.render_autoyast(P.normalize({"method": "automatic"})) == ""


# ------------------------------------------------------------ 端到端

def test_kickstart_generation_uses_structured_partitions():
    result = unattended.generate_unattended_config(
        os_id="centos-7.9",
        hostname="node1",
        admin_password="Admin@123",
        partition={
            "method": "structured",
            "disks": ["sda"],
            "partitions": [
                {"mount": "/boot", "size_mb": 1024, "fstype": "xfs"},
                {"mount": "/", "size_mb": 0},
            ],
        },
        persist=False,
    )
    content = result["config_content"]
    assert "clearpart --all --initlabel --drives=sda" in content
    assert "part /boot --fstype=xfs --size=1024" in content
    assert "part / --fstype=xfs --size=1 --grow" in content
    # 旧模板里写死的 clearpart --none 已被覆盖
    assert "clearpart --none --initlabel" not in content


def test_kickstart_automatic_keeps_old_default():
    result = unattended.generate_unattended_config(
        os_id="centos-7.9", hostname="node1", admin_password="Admin@123",
        partition={"method": "automatic"}, persist=False)
    assert "part / --fstype=xfs --size=1 --grow" in result["config_content"]


def test_kickstart_custom_string_still_passthrough():
    result = unattended.generate_unattended_config(
        os_id="centos-7.9", hostname="node1", admin_password="Admin@123",
        partition={"method": "custom",
                   "custom": "part / --fstype=ext4 --size=1 --grow"},
        persist=False)
    assert "part / --fstype=ext4 --size=1 --grow" in result["config_content"]


def test_preseed_generation_uses_expert_recipe():
    result = unattended.generate_unattended_config(
        os_id="debian-12", hostname="node1", admin_password="Admin@123",
        partition={"method": "structured", "disks": ["sda"], "partitions": [
            {"mount": "/", "size_mb": 20480},
            {"mount": "/data", "size_mb": 0},
        ]},
        persist=False)
    content = result["config_content"]
    assert "partman-auto/expert_recipe" in content
    assert "mountpoint{ /data }" in content
    assert "partman-auto/choose_recipe select atomic" not in content


def test_preseed_automatic_keeps_old_knobs():
    result = unattended.generate_unattended_config(
        os_id="debian-12", hostname="node1", admin_password="Admin@123",
        partition={"method": "automatic"}, persist=False)
    assert "partman-auto/method string regular" in result["config_content"]
    assert "choose_recipe select atomic" in result["config_content"]


def test_autoinstall_generation_uses_storage_config():
    result = unattended.generate_unattended_config(
        os_id="ubuntu-24.04", hostname="node1", admin_password="Admin@123",
        partition={"method": "structured", "disks": ["sda"], "partitions": [
            {"mount": "/", "size_mb": 40960},
        ]},
        persist=False)
    content = result["config_content"]
    assert "storage:" in content
    assert "config:" in content
    # subiquity 的挂载条目字段是 path，且整段必须能解析成 list[dict]
    doc = yaml.safe_load(content)
    config = doc["autoinstall"]["storage"]["config"]
    assert isinstance(config, list)
    assert any(e.get("type") == "mount" and e.get("path") == "/" for e in config)
    assert "      name: lvm" not in content      # 结构化时不再用 layout 简写


def test_autoinstall_automatic_keeps_lvm_layout():
    result = unattended.generate_unattended_config(
        os_id="ubuntu-24.04", hostname="node1", admin_password="Admin@123",
        partition={"method": "automatic"}, persist=False)
    assert "    layout:" in result["config_content"]
    assert "      name: lvm" in result["config_content"]


def test_windows_generation_uses_structured_disk():
    result = unattended.generate_unattended_config(
        os_id="win-srv-2022", hostname="node1", admin_password="P@ssw0rd",
        partition={"method": "structured", "disks": ["0"], "partitions": [
            {"mount": "System Reserved", "size_mb": 500, "fstype": "ntfs"},
            {"mount": "C", "size_mb": 0, "fstype": "ntfs"},
        ]},
        persist=False)
    content = result["config_content"]
    assert "<DiskConfiguration>" in content
    assert "<Size>524288000</Size>" in content
    assert "<Extend>true</Extend>" in content


def test_windows_automatic_keeps_default_disk():
    result = unattended.generate_unattended_config(
        os_id="win-srv-2022", hostname="node1", admin_password="P@ssw0rd",
        partition={"method": "automatic"}, persist=False)
    assert "<Size>500</Size>" in result["config_content"]
    assert "<Label>Windows</Label>" in result["config_content"]


def test_autoyast_generation_includes_partitioning():
    result = unattended.generate_unattended_config(
        os_id="sles-15", hostname="node1", admin_password="Admin@123",
        partition={"method": "structured", "disks": ["sda"], "partitions": [
            {"mount": "/", "size_mb": 20480},
        ]},
        persist=False)
    assert "<partitioning" in result["config_content"]
    assert "<device>/dev/sda</device>" in result["config_content"]


def test_username_creates_extra_user():
    ks = unattended.generate_unattended_config(
        os_id="centos-7.9", hostname="node1", admin_password="Admin@123",
        username="ops", persist=False)
    assert "user --name=ops" in ks["config_content"]

    seed = unattended.generate_unattended_config(
        os_id="debian-12", hostname="node1", admin_password="Admin@123",
        username="ops", persist=False)
    assert "passwd/username string ops" in seed["config_content"]

    ud = unattended.generate_unattended_config(
        os_id="ubuntu-24.04", hostname="node1", admin_password="Admin@123",
        username="ops", persist=False)
    assert "username: ops" in ud["config_content"]

    yast = unattended.generate_unattended_config(
        os_id="sles-15", hostname="node1", admin_password="Admin@123",
        username="ops", persist=False)
    assert "<username>ops</username>" in yast["config_content"]


def test_no_username_keeps_root_only():
    ks = unattended.generate_unattended_config(
        os_id="centos-7.9", hostname="node1", admin_password="Admin@123",
        persist=False)
    assert "user --name" not in ks["config_content"]


# ------------------------- 磁盘上现成的种子文件也不能是坏结构 -------------------------

def test_repo_unattended_seeds_are_well_formed():
    """无人值守目录里的 autoinstall 种子，storage.config 必须是列表。

    现场教训：``ubuntu-24.04-user-data`` 曾把每个分区的键平铺在同一层级，
    YAML 解析成字典，subiquity 报
    ``apply_autoinstall_config: string indices must be integers``
    并掉进调试 shell（PXE 引导 Ubuntu Server 24.04 后没有自动安装）。
    """
    from xibmc.pxe_local import service
    from xibmc.pxe_local.menu_template import _seed_structure_error

    if not service.UNATTENDED_ROOT.is_dir():
        pytest.skip("本地没有无人值守目录")
    checked = 0
    for path in sorted(service.UNATTENDED_ROOT.iterdir()):
        if not path.is_file() or "user-data" not in path.name:
            continue
        checked += 1
        assert not _seed_structure_error(path.name), path.name
    if not checked:
        pytest.skip("没有 autoinstall 种子文件")
