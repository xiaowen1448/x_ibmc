"""无人值守安装配置生成模块。

支持：
- Windows: Autounattend.xml
- RHEL/CentOS/Rocky: Kickstart (ks.cfg)
- Debian/Ubuntu (20.04): Preseed (preseed.cfg)
- Ubuntu (22.04+): Autoinstall user-data (NoCloud 格式)
- SUSE: AutoYaST (autoyast.xml)
"""

from __future__ import annotations

import json
import hashlib
import ipaddress
import secrets
from pathlib import Path
from typing import Any, Optional
from string import Template

from . import config, storage
from .passhash import hash_password as _hash_password

# 无人值守配置存储目录
UNATTENDED_DIR = config.DATA_DIR / "unattended"
UNATTENDED_DIR.mkdir(parents=True, exist_ok=True)


def _partition_plan(data: Optional[dict[str, Any]]):
    """把 partition 入参归一成 partition.PartitionPlan。

    兼容三种历史/新形态：
    * ``{"method": "automatic"}`` → 不结构化，各格式走各自默认；
    * ``{"method": "custom", "custom": "part / ..."}`` → kickstart 原样串
      （``PartitionPlan.raw`` 里带上，渲染时优先用）；
    * ``{"method": "structured", "partitions": [...]}`` → 结构化分区表。
    """
    from . import partition as partition_mod
    plan = partition_mod.normalize(data or {})
    return plan


def _kickstart_partition(plan) -> str:
    """kickstart 的分区指令串：自定义串优先，否则结构化渲染。"""
    raw = (plan.raw or {}).get("custom") or ""
    if raw.strip():
        return raw.strip()
    from . import partition as partition_mod
    return partition_mod.render_kickstart(plan)


def _kickstart_clearpart(plan) -> str:
    """kickstart 的 clearpart 行：结构化方案按 wipe/disks 生成。"""
    if plan.is_structured:
        disks = plan._disk_arg()
        if plan.wipe:
            return ("clearpart --all --initlabel"
                    + (f" --drives={disks}" if disks else ""))
        return "clearpart --none --initlabel"
    return "clearpart --none --initlabel"


def _preseed_partition_block(plan, extra: dict[str, Any]) -> str:
    """preseed 的分区块：结构化走 expert_recipe，否则保留旧的两个旋钮。"""
    from . import partition as partition_mod
    lines = partition_mod.render_preseed_lines(plan)
    if lines:
        return "\n".join(lines)
    return (
        f"d-i partman-auto/method string {extra.get('partition_method', 'regular')}\n"
        f"d-i partman-auto/choose_recipe select {extra.get('partition_recipe', 'atomic')}\n"
        "d-i partman-partitioning/confirm_write_new_label boolean true\n"
        "d-i partman/choose_partition select finish\n"
        "d-i partman/confirm boolean true\n"
        "d-i partman/confirm_nooverwrite boolean true"
    )


def _netplan_prefix(mask: str, default: int = 24) -> int:
    """把点分掩码转成 netplan 要的前缀长度。

    netplan/systemd-networkd 的 ``addresses`` 只认 CIDR 前缀
    （``192.168.1.5/24``），**不认点分掩码**。档案里存的一直是
    ``255.255.255.0`` 这种形式，直接拼进去会得到
    ``192.168.1.5/255.255.255.0``——subiquity 校验网络配置时直接失败，
    现场表现就是装到一半报 "An error occurred. Press enter to start a shell"
    并往 /var/crash 写 install_fail.crash。

    掩码写错/缺失时回落 ``default`` 并让调用方记警告：装错掩码顶多网关不通，
    地址格式非法是整个装机中断。
    """
    raw = str(mask or "").strip()
    if not raw:
        return default
    if raw.isdigit():                       # 已经是前缀长度（"24"）
        value = int(raw)
        return value if 0 <= value <= 32 else default
    try:
        net = ipaddress.ip_network(f"0.0.0.0/{raw}")
    except ValueError:
        return default
    return net.prefixlen


def _autoinstall_netplan(network: dict[str, Any], mac: str = "") -> tuple[str, bool]:
    """渲染 autoinstall 的 network 段，返回 (YAML 片段, 掩码是否合法)。

    ``mac`` 是引导网卡的 MAC（从 DHCP 观测反查）。有它就按 MAC 匹配——
    联想/浪潮/超聚变的机器都是 4 网卡起步，``name: "e*"`` 会把静态地址同时
    配到所有网卡，第二块开始就地址冲突；按 MAC 匹配才认准开机那一块。
    没有 MAC 时退回 ``e*`` 通配（DHCP 场景够用；静态场景调用方会告警）。
    """
    net = network or {}
    dhcp = str(net.get("dhcp", True)).lower() in ("1", "true", "yes", "on")
    # match 的子键要再缩进 2 格（match 本身在 10 格）
    match_lines = (f'            macaddress: "{mac}"' if mac
                   else '            name: "e*"')
    if dhcp:
        return ("""  network:
    network:
      version: 2
      ethernets:
        id0:
          match:
%s
          dhcp4: true
          optional: true""" % match_lines), True

    mask_ok = True
    prefix = _netplan_prefix(net.get("mask", ""))
    if str(net.get("mask") or "").strip() and not str(net.get("mask") or "").strip().isdigit():
        try:
            ipaddress.ip_network(f"0.0.0.0/{str(net.get('mask')).strip()}")
        except ValueError:
            mask_ok = False
    ip = net.get("ip") or "192.168.1.100"
    gateway = net.get("gateway") or "192.168.1.1"
    dns = net.get("dns") or net.get("dns1") or "8.8.8.8"
    return (f"""  network:
    network:
      version: 2
      ethernets:
        id0:
          match:
{match_lines}
          dhcp4: false
          addresses:
            - {ip}/{prefix}
          routes:
            - to: default
              via: {gateway}
          nameservers:
            addresses:
              - {dns}
          optional: true"""), mask_ok


def _autoinstall_storage(plan) -> str:
    """autoinstall 的 storage 段：结构化走 config 列表，否则 lvm/direct。"""
    from . import partition as partition_mod
    structured = partition_mod.render_autoinstall(plan)
    if structured:
        return structured
    method = str((plan.raw or {}).get("method") or "lvm").lower()
    # automatic 也走 lvm：这是改动前的默认行为，保持现场既有装机结果不变
    name = "direct" if method == "direct" else "lvm"
    return ("  storage:\n"
            "    layout:\n"
            f"      name: {name}")


def _kickstart_user_config(username: str, password_hash: str = "") -> str:
    """kickstart 的 user 指令：除 root 外额外建一个普通用户。

    密码与 root 同哈希（调用方不单独传用户密码，避免前端多一个必填项）。
    """
    name = str(username or "").strip()
    if not name:
        return ""
    return (f"user --name={name} --password={password_hash} "
            f"--groups=wheel" if password_hash else f"user --name={name} --groups=wheel")


def _generate_password_hash(password: str) -> str:
    """生成 glibc SHA-512 crypt（``$6$salt$hash``）密码哈希。

    旧实现是 ``sha512(salt+password).hexdigest()``，拼成 ``$6$salt$hex`` 的
    假 crypt 串——anaconda/preseed 用 glibc crypt 校验，两者算法不同，
    装机完成后 root 密码与设置值不匹配，直接登不进去。
    现在走 xibmc/passhash.py 的纯 Python 实现（Python 3.13 已无 crypt 模块），
    与 ``openssl passwd -6`` 输出一致。

    Args:
        password: 明文密码

    Returns:
        ``$6$salt$hash`` 形式的密码哈希
    """
    return _hash_password(password)


# ============================================================================
# Windows Autounattend.xml 模板
# ============================================================================

# Windows 默认磁盘配置（未使用结构化分区时）：500MB 系统保留分区 + 剩余空间 C 盘
WINDOWS_DEFAULT_DISK_CONFIG = """<DiskConfiguration>
                <Disk wcm:action="add">
                    <DiskID>0</DiskID>
                    <WillWipeDisk>true</WillWipeDisk>
                    <CreatePartitions>
                        <CreatePartition wcm:action="add">
                            <Order>1</Order>
                            <Type>Primary</Type>
                            <Size>500</Size>
                        </CreatePartition>
                        <CreatePartition wcm:action="add">
                            <Order>2</Order>
                            <Type>Primary</Type>
                            <Extend>true</Extend>
                        </CreatePartition>
                    </CreatePartitions>
                    <ModifyPartitions>
                        <ModifyPartition wcm:action="add">
                            <Order>1</Order>
                            <PartitionID>1</PartitionID>
                            <Format>NTFS</Format>
                            <Label>System</Label>
                            <Active>true</Active>
                        </ModifyPartition>
                        <ModifyPartition wcm:action="add">
                            <Order>2</Order>
                            <PartitionID>2</PartitionID>
                            <Format>NTFS</Format>
                            <Label>Windows</Label>
                            <Letter>C</Letter>
                        </ModifyPartition>
                    </ModifyPartitions>
                </Disk>
            </DiskConfiguration>"""

WINDOWS_AUTOUNATTEND_TEMPLATE = r"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend">
    <settings pass="windowsPE">
        <component name="Microsoft-Windows-International-Core-WinPE" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
            <SetupUILanguage>
                <UILanguage>${ui_language}</UILanguage>
            </SetupUILanguage>
            <InputLocale>${input_locale}</InputLocale>
            <SystemLocale>${system_locale}</SystemLocale>
            <UILanguage>${ui_language}</UILanguage>
            <UserLocale>${user_locale}</UserLocale>
        </component>
        <component name="Microsoft-Windows-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
            ${disk_config}            <ImageInstall>
                <OSImage>
                    <InstallTo>
                        <DiskID>0</DiskID>
                        <PartitionID>2</PartitionID>
                    </InstallTo>
                </OSImage>
            </ImageInstall>
            <UserData>
                <ProductKey>
                    <Key>${product_key}</Key>
                </ProductKey>
                <AcceptEula>true</AcceptEula>
                <FullName>${admin_name}</FullName>
                <Organization>${organization}</Organization>
            </UserData>
        </component>
    </settings>
    <settings pass="specialize">
        <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
            <ComputerName>${hostname}</ComputerName>
            <TimeZone>${timezone}</TimeZone>
        </component>
        <component name="Microsoft-Windows-TCPIP" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
            <Interfaces>
                <Interface wcm:action="add">
                    <Identifier>${network_adapter}</Identifier>
                    <Ipv4Settings>
                        <DhcpEnabled>${dhcp_enabled}</DhcpEnabled>
                    </Ipv4Settings>
                    <UnicastIpAddresses>
                        <IpAddress wcm:action="add" wcm:keyValue="1">${ip_address}/${subnet_mask}</IpAddress>
                    </UnicastIpAddresses>
                    <Routes>
                        <Route wcm:action="add">
                            <Identifier>0</Identifier>
                            <Prefix>0.0.0.0/0</Prefix>
                            <NextHopAddress>${gateway}</NextHopAddress>
                        </Route>
                    </Routes>
                </Interface>
            </Interfaces>
        </component>
        <component name="Microsoft-Windows-DNS-Client" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
            <Interfaces>
                <Interface wcm:action="add">
                    <Identifier>${network_adapter}</Identifier>
                    <DNSServerSearchOrder>
                        <IpAddress wcm:action="add" wcm:keyValue="1">${dns_server_1}</IpAddress>
                        <IpAddress wcm:action="add" wcm:keyValue="2">${dns_server_2}</IpAddress>
                    </DNSServerSearchOrder>
                </Interface>
            </Interfaces>
        </component>
    </settings>
    <settings pass="oobeSystem">
        <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
            <AutoLogon>
                <Password>
                    <Value>${admin_password}</Value>
                    <PlainText>true</PlainText>
                </Password>
                <Enabled>true</Enabled>
                <Username>${admin_name}</Username>
            </AutoLogon>
            <OOBE>
                <HideEULAPage>true</HideEULAPage>
                <HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE>
                <NetworkLocation>Work</NetworkLocation>
                <ProtectYourPC>3</ProtectYourPC>
            </OOBE>
            <UserAccounts>
                <AdministratorPassword>
                    <Value>${admin_password}</Value>
                    <PlainText>true</PlainText>
                </AdministratorPassword>
            </UserAccounts>
            <RegisteredOrganization>${organization}</RegisteredOrganization>
            <RegisteredOwner>${admin_name}</RegisteredOwner>
        </component>
    </settings>
</unattend>
"""


# ============================================================================
# RHEL/CentOS Kickstart 模板
# ============================================================================

RHEL_KICKSTART_TEMPLATE = r"""# Kickstart file for ${os_name}
# Generated by x_ibmc

# Install OS instead of upgrade
install

# 安装源：由内核命令行的 inst.repo= 提供（PXE 场景没有光驱）。
# 这里**不能**写 cdrom/url --url=：kickstart 的源会覆盖内核行，anaconda 于是
# 去找不存在的光盘，报 "Error setting up base repository" 后退回交互安装
# （2026-11-13 现场：CentOS 能进自己的图形安装页，但无人值守不生效）。
${media_cmd}

# 安装器界面：graphical（默认，加载系统自己的图形安装页面）或 text
${installer_ui_cmd}

# System language
lang ${language}

# Keyboard layouts
keyboard ${keyboard}

# Root password
# Root password
rootpw --iscrypted ${root_password_hash}
${user_config}

# System authorization information
auth --enableshadow --passalgo=sha512
# SELinux configuration
selinux --${selinux}

# Firewall configuration
firewall --${firewall}

# Network information
${network_config}

# System timezone
timezone ${timezone} ${ntp_server_cmd}

# System bootloader configuration
bootloader --append=" crashkernel=auto" --location=mbr --boot-drive=${boot_drive}

# Partition clearing information
${clearpart_cmd}

# Disk partitioning information
${partition_config}

# Reboot after installation
reboot

%packages
@^${package_group}
${extra_packages}
%end

%post --log=/root/ks-post.log
# Post-installation script
echo "Post-installation completed at $(date)" >> /root/ks-post.log
%end
"""


# ============================================================================
# Debian/Ubuntu Preseed 模板
# ============================================================================

DEBIAN_PRESEED_TEMPLATE = r"""# Preseed file for ${os_name}
# Generated by x_ibmc

# Locale and keyboard
d-i debian-installer/locale string ${locale}
d-i keyboard-configuration/xkb-keymap select ${keyboard}

# Network configuration
${hostname_config}
d-i netcfg/choose_interface select ${network_interface}
${network_config}

# Mirror settings
d-i mirror/country string manual
d-i mirror/http/hostname string ${mirror_hostname}
d-i mirror/http/directory string ${mirror_directory}
d-i mirror/http/proxy string

# Clock and timezone
d-i clock-setup/utc boolean true
d-i time/zone string ${timezone}
d-i clock-setup/ntp boolean true
d-i clock-setup/ntp-server string ${ntp_server}

# Partitioning
${partition_config}

# Account setup
d-i passwd/root-login boolean true
d-i passwd/root-password-crypted password ${root_password_hash}
d-i passwd/user-fullname string ${user_fullname}
d-i passwd/username string ${username}
d-i passwd/user-password-crypted password ${user_password_hash}

# Apt setup
d-i apt-setup/services-select multiselect security, updates
d-i apt-setup/non-free boolean true
d-i apt-setup/contrib boolean true

# Package selection
tasksel tasksel/first multiselect ${tasks}
d-i pkgsel/include string ${extra_packages}
d-i pkgsel/upgrade select ${upgrade_policy}

# Boot loader installation
d-i grub-installer/only_debian boolean true
d-i grub-installer/with_other_os boolean true
d-i grub-installer/bootdev string ${boot_drive}

# Installation complete
d-i finish-install/reboot_in_progress note
"""


# ============================================================================
# 配置生成函数
# ============================================================================

def _default_base_url(target_ip: str = "") -> str:
    """无人值守配置里控制台对外基址的兜底推断。

    优先用 **PXE 服务的 media_base_url**（监听网卡地址）：PXE 客户端既然
    能从这儿取到菜单，就一定能访问到它——装机完成回呼（late-commands /
    %post）指向它才有效。不能再兜底到 ``config.HOST``：那是主机的主网卡
    地址（可能是 WiFi / 办公网），PXE 客户端路由不到，回呼会带着
    ``|| true`` 静默失败，控制台永远等不到"已装机"。
    """
    try:
        from .pxe_local import service as pxe_service
        base = str(pxe_service.get_config().get("media_base_url") or "").strip()
        if base:
            return base.rstrip("/")
    except Exception:  # noqa: BLE001 - PXE 配置读不到就按老逻辑推断
        pass
    from .orchestrator import _select_source_ip
    return f"http://{_select_source_ip(target_ip)}:{config.PORT}"


def generate_unattended_config(
    os_id: str,
    hostname: str,
    admin_password: str,
    network: Optional[dict[str, Any]] = None,
    partition: Optional[dict[str, Any]] = None,
    timezone: str = "Asia/Shanghai",
    extra_params: Optional[dict[str, Any]] = None,
    target_ip: str = "",
    persist: bool = True,
    username: str = "",
    base_url: str = "",
    mac: str = "",
) -> dict[str, Any]:
    """生成无人值守安装配置。
    Args:
        os_id: 操作系统 ID
        hostname: 主机名
        admin_password: 管理员密码
        network: 网络配置 {dhcp: bool, ip, mask, gateway, dns}
        partition: 分区配置，三种形态：
            ``{"method": "automatic"}`` 自动分区；
            ``{"method": "custom", "custom": "part / ..."}`` kickstart 原样指令串；
            ``{"method": "structured", "disks": [...], "partitions": [...]}``
            结构化分区表（见 xibmc/partition.py）
        timezone: 时区
        extra_params: 额外参数
        username: 除 root 外额外创建的普通用户名（留空则只建 root）
        base_url: 控制台对外基址（装机完成回呼用）；留空按 target_ip 推断
        mac: 引导网卡 MAC。autoinstall 按它匹配网卡（服务器多网卡时按名字
            通配会把静态地址配到所有网卡导致地址冲突）；留空退回通配。
    
    Returns:
        配置信息 {config_url, config_path, config_type, config_content}
    """
    from .catalog.os_images import get_os
    
    os_info = get_os(os_id)
    if not os_info:
        raise ValueError(f"未知的操作系统: {os_id}")
    
    install_method = os_info["install_method"]
    family = os_info["family"]
    
    # 根据目标 IP 动态选择服务地址：优先 PXE 服务地址（客户端必然可达），
    # 见 _default_base_url 的说明
    base_url = base_url.strip().rstrip("/") or _default_base_url(target_ip)
    
    # 生成唯一任务 ID
    task_id = f"unattended_{hostname}_{int(__import__('time').time())}"
    
    # 根据安装方法生成配置
    # ESXi 的 catalog install_method 也写作 kickstart，但它是 VMware weasel
    # 脚本、与 RHEL 系完全不同，必须**先于** kickstart 分支判家族
    if family == "esxi":
        return _generate_esxi_kickstart(task_id, os_info, hostname, admin_password,
                                        network, partition, timezone, extra_params,
                                        base_url, persist, username)
    if install_method == "autounattend":
        return _generate_windows_config(task_id, os_info, hostname, admin_password, network, partition, timezone, extra_params, base_url, persist, username)
    elif install_method == "kickstart":
        return _generate_kickstart_config(task_id, os_info, hostname, admin_password, network, partition, timezone, extra_params, base_url, persist, username)
    elif install_method == "preseed":
        return _generate_preseed_config(task_id, os_info, hostname, admin_password, network, partition, timezone, extra_params, base_url, persist, username)
    elif install_method == "autoinstall":
        return _generate_autoinstall_config(task_id, os_info, hostname, admin_password, network, partition, timezone, extra_params, base_url, persist, username, mac)
    elif install_method == "autoyast":
        return _generate_autoyast_config(task_id, os_info, hostname, admin_password, network, partition, timezone, extra_params, base_url, persist, username)
    else:
        raise ValueError(f"不支持的安装方法: {install_method}")


def _generate_windows_config(
    task_id: str,
    os_info: dict[str, Any],
    hostname: str,
    admin_password: str,
    network: Optional[dict[str, Any]],
    partition: Optional[dict[str, Any]],
    timezone: str,
    extra_params: Optional[dict[str, Any]],
    base_url: str = "",
    persist: bool = True,
    username: str = "",
) -> dict[str, Any]:
    """生成 Windows Autounattend.xml 配置。"""
    extra = extra_params or {}
    
    # 网络配置
    network = network or {}
    dhcp_enabled = str(network.get("dhcp", True)).lower()
    
    if dhcp_enabled == "true":
        ip_address = ""
        subnet_mask = ""
        gateway = ""
        dns_server_1 = ""
        dns_server_2 = ""
    else:
        ip_address = network.get("ip", "192.168.1.100")
        subnet_mask = network.get("mask", "24")
        gateway = network.get("gateway", "192.168.1.1")
        dns_server_1 = network.get("dns") or network.get("dns1") or "8.8.8.8"
        dns_server_2 = network.get("dns2", "8.8.4.4")
    
    # 磁盘分区：结构化分区表 → <DiskConfiguration>；否则用内置默认（500MB 系统盘 + 剩余 C 盘）
    from . import partition as partition_mod
    disk_plan = partition_mod.normalize(partition or {})
    disk_config = (partition_mod.render_autounattend(disk_plan)
                   or WINDOWS_DEFAULT_DISK_CONFIG)

    # 替换模板变量
    template = Template(WINDOWS_AUTOUNATTEND_TEMPLATE)
    content = template.safe_substitute(
        ui_language=extra.get("ui_language", "zh-CN"),
        input_locale=extra.get("input_locale", "zh-CN"),
        system_locale=extra.get("system_locale", "zh-CN"),
        user_locale=extra.get("user_locale", "zh-CN"),
        product_key=extra.get("product_key", ""),
        admin_name=extra.get("admin_name", "Administrator"),
        organization=extra.get("organization", "Organization"),
        hostname=hostname[:15],  # Windows 主机名最长 15 字符
        timezone=timezone,
        network_adapter=extra.get("network_adapter", "Ethernet"),
        dhcp_enabled=dhcp_enabled,
        ip_address=ip_address,
        subnet_mask=subnet_mask,
        gateway=gateway,
        dns_server_1=dns_server_1,
        dns_server_2=dns_server_2,
        admin_password=admin_password,
        disk_config=disk_config,
    )
    
    # 保存配置文件
    config_path = UNATTENDED_DIR / f"{task_id}_Autounattend.xml"
    if persist:
        config_path.write_text(content, encoding="utf-8")
    
    # 生成访问 URL（使用动态选择的 base_url）
    url_prefix = base_url or _default_base_url()
    config_url = f"{url_prefix}/api/unattended/{task_id}"
    
    return {
        "task_id": task_id,
        "config_type": "autounattend",
        "config_path": str(config_path),
        "config_url": config_url,
        "config_content": content,
        "boot_parameter": "",  # Windows 需要特殊处理
    }


def _generate_kickstart_config(
    task_id: str,
    os_info: dict[str, Any],
    hostname: str,
    admin_password: str,
    network: Optional[dict[str, Any]],
    partition: Optional[dict[str, Any]],
    timezone: str,
    extra_params: Optional[dict[str, Any]],
    base_url: str = "",
    persist: bool = True,
    username: str = "",
) -> dict[str, Any]:
    """生成 RHEL/CentOS Kickstart 配置。"""
    extra = extra_params or {}
    
    # 生成密码哈希（使用跨平台实现）
    root_password_hash = _generate_password_hash(admin_password)
    
    # 网络配置
    network = network or {}
    dhcp_enabled = network.get("dhcp", True)
    
    if dhcp_enabled:
        network_config = "network --bootproto=dhcp --hostname=%s" % hostname
    else:
        ip = network.get("ip", "192.168.1.100")
        mask = network.get("mask", "255.255.255.0")
        gateway = network.get("gateway", "192.168.1.1")
        dns = network.get("dns") or network.get("dns1") or "8.8.8.8"
        network_config = f"network --bootproto=static --ip={ip} --netmask={mask} --gateway={gateway} --nameserver={dns} --hostname={hostname}"
    
    # 分区配置：结构化分区表 / 自定义指令串 / 自动分区三种形态
    plan = _partition_plan(partition)
    if not plan.is_structured and not (plan.raw or {}).get("custom"):
        partition_config = """part /boot --fstype=xfs --size=1024
part swap --fstype=swap --size=4096
part / --fstype=xfs --size=1 --grow"""
    else:
        partition_config = _kickstart_partition(plan)
    clearpart_cmd = _kickstart_clearpart(plan)
    
    # 安装器界面：默认 graphical——加载系统自己的图形安装页面
    # （anaconda GUI，经 BMC 远程控制台就能看能点），而不是被 kickstart 的
    # ``text`` 摁在命令行安装页。串口/无显示环境用 extra_params.installer_ui=text 退回。
    installer_ui = str(extra.get("installer_ui") or "graphical").strip().lower()
    if installer_ui not in ("graphical", "text"):
        installer_ui = "graphical"
    installer_ui_cmd = "graphical" if installer_ui == "graphical" else "text"

    # 替换模板变量
    template = Template(RHEL_KICKSTART_TEMPLATE)
    content = template.safe_substitute(
        os_name=os_info["name"],
        # PXE 场景安装源在内核行 inst.repo= 上；写 cdrom 会让 anaconda 覆盖它
        media_cmd=extra.get(
            "media_cmd",
            "# install source comes from inst.repo= on the kernel command line"),
        installer_ui_cmd=installer_ui_cmd,
        language=extra.get("language", "en_US.UTF-8"),
        keyboard=extra.get("keyboard", "us"),
        root_password_hash=root_password_hash,
        selinux=extra.get("selinux", "enforcing"),
        firewall=extra.get("firewall", "enabled"),
        network_config=network_config,
        timezone=timezone,
        ntp_server_cmd=extra.get("ntp_server_cmd", "--ntpservers=ntp.aliyun.com"),
        boot_drive=extra.get("boot_drive", "sda"),
        clearpart_cmd=clearpart_cmd,
        partition_config=partition_config,
        user_config=_kickstart_user_config(username, root_password_hash),
        # 桌面版：RHEL 系装 @workstation-product-environment（GNOME 桌面），
        # 服务器版保持 minimal；extra_params.package_group 仍可覆盖
        package_group=extra.get(
            "package_group",
            "workstation-product-environment"
            if (os_info.get("desktop") or "desktop" in str(os_info.get("id") or ""))
            else "minimal"),
        extra_packages=extra.get("extra_packages", "wget curl vim"),
    )
    # 保存配置文件
    config_path = UNATTENDED_DIR / f"{task_id}_ks.cfg"
    if persist:
        config_path.write_text(content, encoding="utf-8")
    
    # 生成访问 URL（使用动态选择的 base_url）
    url_prefix = base_url or _default_base_url()
    config_url = f"{url_prefix}/api/unattended/{task_id}"
    
    # 生成启动参数
    boot_parameter = f"ks={config_url}"
    
    return {
        "task_id": task_id,
        "config_type": "kickstart",
        "config_path": str(config_path),
        "config_url": config_url,
        "config_content": content,
        "boot_parameter": boot_parameter,
    }


def _generate_preseed_config(
    task_id: str,
    os_info: dict[str, Any],
    hostname: str,
    admin_password: str,
    network: Optional[dict[str, Any]],
    partition: Optional[dict[str, Any]],
    timezone: str,
    extra_params: Optional[dict[str, Any]],
    base_url: str = "",
    persist: bool = True,
    username: str = "",
) -> dict[str, Any]:
    """生成 Debian/Ubuntu Preseed 配置。"""
    extra = extra_params or {}
    
    # 生成密码哈希（使用跨平台实现）
    root_password_hash = _generate_password_hash(admin_password)
    user_password_hash = root_password_hash
    
    # 网络配置
    network = network or {}
    dhcp_enabled = network.get("dhcp", True)
    # hostname 里不带域名；域名默认取 hostname 第一段之外的常见写法，留空由现场在 extra 里指定
    domain = str(extra.get("domain", "") or "localdomain")
    
    if dhcp_enabled:
        network_config = "d-i netcfg/get_ipaddress string\nd-i netcfg/get_netmask string\nd-i netcfg/get_gateway string\nd-i netcfg/get_nameservers string\nd-i netcfg/confirm_static boolean false"
    else:
        ip = network.get("ip", "192.168.1.100")
        mask = network.get("mask", "255.255.255.0")
        gateway = network.get("gateway", "192.168.1.1")
        dns = network.get("dns") or network.get("dns1") or "8.8.8.8"
        network_config = f"""d-i netcfg/disable_autoconfig boolean true
d-i netcfg/get_ipaddress string {ip}
d-i netcfg/get_netmask string {mask}
d-i netcfg/get_gateway string {gateway}
d-i netcfg/get_nameservers string {dns}
d-i netcfg/confirm_static boolean true"""
    # hostname 必须显式给出，否则 debian-installer 会停在交互式提问上，
    # 无人值守批量装机直接卡死（批量装机按机器设置 hostname 的关键）
    hostname_config = (f"d-i netcfg/get_hostname string {hostname}\n"
                       f"d-i netcfg/get_domain string {domain}")
    
    # 分区配置：结构化走 expert_recipe，否则沿用 extra_params 的两个旋钮
    partition_plan = _partition_plan(partition)
    partition_block = _preseed_partition_block(partition_plan, extra)

    # 替换模板变量
    template = Template(DEBIAN_PRESEED_TEMPLATE)
    content = template.safe_substitute(
        os_name=os_info["name"],
        locale=extra.get("locale", "en_US.UTF-8"),
        keyboard=extra.get("keyboard", "us"),
        network_interface=extra.get("network_interface", "auto"),
        hostname_config=hostname_config,
        network_config=network_config,
        mirror_hostname=extra.get("mirror_hostname", "archive.ubuntu.com"),
        mirror_directory=extra.get("mirror_directory", "/ubuntu"),
        timezone=timezone,
        ntp_server=extra.get("ntp_server", "ntp.aliyun.com"),
        partition_config=partition_block,
        root_password_hash=root_password_hash,
        user_fullname=extra.get("user_fullname", "Administrator"),
        username=username or extra.get("username", "admin"),
        user_password_hash=user_password_hash,
        # 桌面版：Debian/Ubuntu 的 preseed 用 tasksel 装桌面任务
        # （standard, desktop = GNOME）；服务器版保持标准 + ssh
        tasks=extra.get(
            "tasks",
            "standard, desktop"
            if (os_info.get("desktop") or "desktop" in str(os_info.get("id") or ""))
            else "standard, ssh-server"),
        extra_packages=extra.get("extra_packages", "wget curl vim"),
        upgrade_policy=extra.get("upgrade_policy", "safe-upgrade"),
        boot_drive=extra.get("boot_drive", "/dev/sda"),
    )
    
    # 保存配置文件
    config_path = UNATTENDED_DIR / f"{task_id}_preseed.cfg"
    if persist:
        config_path.write_text(content, encoding="utf-8")
    
    # 生成访问 URL（使用动态选择的 base_url）
    url_prefix = base_url or _default_base_url()
    config_url = f"{url_prefix}/api/unattended/{task_id}"
    
    # 生成启动参数
    boot_parameter = f"auto=true priority=critical url={config_url}"
    
    return {
        "task_id": task_id,
        "config_type": "preseed",
        "config_path": str(config_path),
        "config_url": config_url,
        "config_content": content,
        "boot_parameter": boot_parameter,
    }


def _updates_value(extra: dict[str, Any]) -> str:
    """autoinstall 的 updates 取值：security / all，默认 security。

    注意**没有 none**：subiquity 的 Updates 控制器只认这两个值，传别的会
    直接以 ``Malformed autoinstall in 'updates' section`` 失败并掉进调试
    shell（现场踩过：写 none 结果连安装都没开始）。
    想彻底不更新就在目标系统里关 unattended-upgrades（见下方注释）。
    """
    value = str((extra or {}).get("updates") or "security").strip().lower()
    return value if value in ("security", "all") else "security"


# mirror-selection.primary 的默认镜像顺序：subiquity 会依次探测，选第一个
# 可用的。快的放前面——装内核阶段要拉几十个包，镜像慢一两秒就表现为
# 「卡在 installing kernel 很久不动」。换环境/换国家时改这里即可。
#
# 第一候选固定是**控制台自己的 apt 反向代理**（``<控制台基址>/apt/``，路由见
# api/routes/local_pxe.py 的 serve_apt_mirror）。原因：PXE 客户端所在的网段
# 常常没有外网出口（网关就是控制台，Windows 默认不转发），基础安装能靠
# ``fallback: offline-install`` 用 ISO 兜底，但 ``packages:`` 里的包必须 apt
# 联网下载——桌面版的 ubuntu-desktop 不在 live-server ISO 里，客户端出不去网
# 时那一步必然失败（curtin system-install --download-only 退 100，
# 表现成 subiquity/Install/install 崩）。让控制台代取后，客户端只要可达控制台
# 就能装全。控制台连不上外网时探测失败，自动落到后面的公网镜像，不会比以前差。
_PUBLIC_APT_MIRRORS = (
    "http://mirrors.aliyun.com/ubuntu",
    "http://mirrors.cloud.tencent.com/ubuntu",
    "http://archive.ubuntu.com/ubuntu",
)


def _internal_apt_mirror(base_url: str) -> str:
    """控制台 apt 反向代理基址；拿不到 base_url 时返回空串（退回公网镜像）。"""
    base = (base_url or "").strip().rstrip("/")
    return f"{base}/apt/" if base else ""


def _apt_mirrors(extra: dict[str, Any], base_url: str = "") -> list[str]:
    """解析 primary 镜像列表；``extra_params.apt_mirrors`` 可覆盖默认顺序。

    字符串（逗号/分号分隔）或列表都认，留空则用默认（控制台代理 + 公网镜像）。
    """
    raw = (extra or {}).get("apt_mirrors")
    if isinstance(raw, str):
        mirrors = [m.strip() for m in raw.replace(";", ",").split(",") if m.strip()]
    elif isinstance(raw, (list, tuple)):
        mirrors = [str(m).strip() for m in raw if str(m).strip()]
    else:
        mirrors = []
    if mirrors:
        return mirrors
    default: list[str] = []
    internal = _internal_apt_mirror(base_url)
    if internal:
        default.append(internal)
    default.extend(_PUBLIC_APT_MIRRORS)
    return default


def _apt_mirror_lines(extra: dict[str, Any], base_url: str = "") -> str:
    """渲染 ``mirror-selection.primary`` 的 YAML 列表（含缩进）。"""
    return "".join(f'        - uri: "{m}"\n' for m in _apt_mirrors(extra, base_url))


def _security_mirror(extra: dict[str, Any], base_url: str = "") -> str:
    """security 口袋的镜像：默认跟 primary 第一个一致。

    ``extra_params.apt_security_mirror`` 可单独覆盖——有些环境的 security
    口袋要走另一个源。
    """
    raw = str((extra or {}).get("apt_security_mirror") or "").strip()
    return raw or _apt_mirrors(extra, base_url)[0]


def _install_done_late_command(hostname: str, base_url: str) -> str:
    """autoinstall 的装机完成回呼（与 kickstart %post 的回呼一致）。

    带上序列号 POST 到 ``/pxe/install-done``，控制台据此把该机器标记为
    已装机；``|| true`` 保证回呼失败不影响安装本身。
    返回值是 **YAML 单引号标量**（内部单引号按 YAML 规则双写）。
    """
    base = (base_url or "").rstrip("/") or _default_base_url()
    cmd = (
        "curl -s -m 10 -X POST "
        '-H "X-System-Serial-Number: $(cat /sys/class/dmi/id/product_serial 2>/dev/null)" '
        '-H "Content-Type: application/json" '
        f'-d \'{{"status":"installed","hostname":"{hostname}"}}\' '
        f'"{base}/pxe/install-done" || true'
    )
    return "'" + cmd.replace("'", "''") + "'"


def _cdrom_fstab_cleanup_command() -> str:
    """清掉 casper live 安装带进目标系统的 ``/cdrom`` fstab 项。

    现场实证（2026-11-12）：live-server PXE 装机成功后重启，systemd 卡在
    ``[FAILED] Failed unmounting cdrom.mount - /cdrom``——casper 的 live
    环境把安装介质挂在 ``/cdrom``，这个挂载项被带进目标系统的
    ``/etc/fstab``，之后每次关机/重启 systemd 都要尝试卸载它；机器上没有
    光驱/介质，卸载必然失败，每个单元卡满 90 秒超时才继续（批量装机重启
    集体变慢，还伴随一串 ``[FAILED] Failed unmounting`` 刷屏）。

    做法：装机末尾把 fstab 里**挂载点（第 2 字段）是 /cdrom** 的行删掉。
    fstab 由 curtin 按 storage 配置生成，删掉这一行不影响根分区与数据盘
    挂载；没有该行时命令是空操作。``|| true`` 保证任何情况下都不中断安装。
    返回值是 **YAML 单引号标量**（内部单引号按 YAML 规则双写）。
    """
    cmd = (
        "curtin in-target --target=/target -- "
        "sh -c \"grep -v '[[:space:]]/cdrom[[:space:]]' /etc/fstab "
        "> /etc/fstab.tmp && mv /etc/fstab.tmp /etc/fstab\" || true"
    )
    return "'" + cmd.replace("'", "''") + "'"


def _live_env_cdrom_mask_command() -> str:
    """live 环境屏蔽 ``cdrom.mount``，避免安装器重启时卡死在卸载 /cdrom。

    现场实证（2026-11-12）：live-server 装机完成后重启，systemd 停在
    ``[FAILED] Failed unmounting cdrom.mount - /cdrom`` 再也不往下走——
    casper 把 NFS 解包树挂在 ``/cdrom``，live 环境关机时卸载它失败，
    随后**整个关机流程挂死**（客户机 CPU 归零、VMware Tools 心跳超时、
    屏幕只剩那一行 FAILED，永不了重启），每次装机完都要人工 reset。

    mask 只影响 **live 环境**（本命令不带 in-target，改的是装机环境自己的
    ``/etc/systemd/system``）：``/cdrom`` 照常挂载、安装器照常用，只是
    关机时 systemd 不再尝试卸载它——NFS 是只读导出，重启自然断开，无需
    卸载。目标系统那份 ``/cdrom`` fstab 清理由
    ``_cdrom_fstab_cleanup_command`` 负责，两边都要治。
    """
    cmd = "systemctl mask cdrom.mount || true"
    return "'" + cmd.replace("'", "''") + "'"


def _live_env_snapd_mask_command() -> str:
    """live 环境屏蔽 ``snapd.seeded`` / ``snapd.apparmor``，避免装机结束关机卡死。

    现场实证（2026-11-13，Ubuntu Desktop 24.04 netboot ISO 装机）：装完关机时
    屏幕停在

        Starting sysstat-collect.service ...
        [FAILED] Failed to start snapd.seeded.service - Wait until snapd is fully seeded

    然后**再也不往下走**。桌面 live 环境预置了约 1GB 的 snap（firefox /
    gnome-42-2204 / core22 / snap-store / thunderbird …），关机时 snapd 要等
    种子进程收尾，内网没有 snap store，种子必然失败 → 关机流程挂死。
    mask 只影响 **live 环境**（不带 in-target，改的是装机环境自己的 unit），
    安装器本身早已跑完，不受影响；目标系统那一份由
    ``_target_snapd_mask_command`` 负责。

    **只 mask ``snapd.seeded.service``，不动 ``snapd.apparmor``**：live 环境里
    subiquity 自己就是 snap，snapd.apparmor 被 mask 会让 snap 程序跑不起来，
    有把装机器本身搞挂的风险。等种子这件事本身没有存在价值，屏蔽它是安全的。
    """
    cmd = ("systemctl mask snapd.seeded.service || true")
    return "'" + cmd.replace("'", "''") + "'"

def _target_snapd_mask_command() -> str:
    """目标系统屏蔽 snapd 种子等待（内网无 snap store，seeded 必然失败）。

    桌面版装机后第一次开机，``snapd.seeded.service`` 会等预置 snap 种子完成；
    离线环境下它永远成功不了，于是每次开机/关机都卡一段并刷一条 FAILED。
    这里直接 mask + disable：GNOME 本体是 deb 装的，不依赖 snap 种子；
    真需要 snap 的机器（有外网）把这两行从应答文件里去掉即可
    （``extra_params.keep_snapd_seeded``）。
    """
    cmd = (
        "curtin in-target --target=/target -- "
        "sh -c \"systemctl mask snapd.seeded.service snapd.apparmor.service "
        "2>/dev/null; systemctl disable snapd.seeded.service "
        "snapd.apparmor.service 2>/dev/null; true\" || true"
    )
    return "'" + cmd.replace("'", "''") + "'"


def _keep_snapd_seeded(extra: dict[str, Any]) -> bool:
    """``extra_params.keep_snapd_seeded`` 是否保留 snap 种子（默认关=屏蔽）。"""
    raw = (extra or {}).get("keep_snapd_seeded")
    if isinstance(raw, bool):
        return raw
    text = str(raw if raw is not None else "").strip().lower()
    return text in ("1", "true", "on", "yes")


def _reboot_watchdog_enabled(extra: dict[str, Any]) -> bool:
    """装机完成强制重启兜底是否开启（``extra_params.reboot_watchdog``，默认 on）。"""
    raw = (extra or {}).get("reboot_watchdog", "on")
    if isinstance(raw, bool):
        return raw
    text = str(raw if raw is not None else "on").strip().lower()
    return text not in ("off", "none", "false", "no", "0")


def _reboot_watchdog_block(extra: dict[str, Any]) -> str:
    """装机完成后的强制重启兜底（live 环境关机挂死时救命）。

    为什么不是后台 ``sleep 90; reboot -f``：systemd 关机顺序是
    **先杀进程、后卸载文件系统**，cdrom.mount 的卸载失败发生在最后一步，
    那时后台进程早就被杀了，根本来不及开火（2026-11-12 现场就是这样：
    兜底写了也没用，机器照样卡死）。

    正确做法是装一个**关机事务级 systemd 单元**：``WantedBy=shutdown.target``
    让它在杀进程阶段之后、卸载文件系统之前启动；``ExecStart`` 立刻返回
    （真看门狗在后台跑），所以不会拖住 shutdown.target。之后：

    * 正常关机 → 走到最后一步时系统重启（或最终清理阶段把后台进程收掉），
      看门狗不开火；
    * 卸载卡死（如 /cdrom 卸不掉）→ shutdown 永远走不到最后一步，后台
      看门狗活过 120 秒后 ``reboot -f`` 硬重启，保证机器一定进目标系统。

    硬重启对这台机器是安全的：live 根是 NFS 只读导出 + tmpfs overlay，
    没有需要回写的状态；目标系统装在本地盘，装机阶段已同步完成。

    开关：``extra_params.reboot_watchdog``（默认 on）。返回空串表示关闭。
    """
    if not _reboot_watchdog_enabled(extra):
        return ""
    script = """#!/bin/sh
# x_ibmc 关机看门狗：卸载文件系统卡死时强制重启（装在 live 环境里）
set -u
mkdir -p /etc/systemd/system/shutdown.target.wants
cat > /etc/systemd/system/xibmc-reboot-watchdog.service <<'UNIT'
[Unit]
Description=x_ibmc shutdown watchdog: force reboot if shutdown stalls
DefaultDependencies=no
WantedBy=shutdown.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c '(sleep 120; reboot -f) >/dev/null 2>&1 &'
UNIT
ln -sf /etc/systemd/system/xibmc-reboot-watchdog.service \\
  /etc/systemd/system/shutdown.target.wants/xibmc-reboot-watchdog.service
systemctl enable xibmc-reboot-watchdog.service >/dev/null 2>&1 || true
echo 'x_ibmc: shutdown watchdog installed (120s)'
"""
    return "    - |\n" + _indent_block(script) + "\n"


def _desktop_install_command(base_url: str) -> str:
    """在 late-commands 里从控制台 apt 代理装 ubuntu-desktop。

    **为什么不放在 ``packages:`` 里**（2026-11-12 崩溃报告实证）：
    netboot=NFS 的 live 环境里，subiquity 的 ``apt.mirror-selection`` 只
    写进了**探测用的临时 overlay**（``/tmp/tmp*/mount``），真正的 ``/target``
    的 apt 源始终是 ``file:/cdrom``（live-server ISO）。ubuntu-desktop 不在
    ISO 里 → ``E: Unable to locate package ubuntu-desktop`` →
    ``curtin system-install --download-only`` 退 100 → 装机失败掉 shell。

    late-commands 在全部装机步骤之后执行，这时**自己写源、自己装**，
    不依赖 subiquity 的 mirror 机制，稳定可控。控制台代理已实测可用
    （``apt-get update`` + ubuntu-desktop Candidate 均在代理的
    noble/main 里），且代理对上游 5xx 有重试、pool/ deb 有本地缓存。

    **``--no-install-recommends`` 必须有**（2026-11-12 实测）：24.04 的
    ``firefox`` 是 ``Pre-Depends: snapd`` 的 snap 过渡包，且属于
    ubuntu-desktop 的 **Recommends**。内网连不上 snap store、snap 的
    configure hook 又 ``mkdir: Permission denied`` → dpkg 退 1、整个
    apt 事务中断。禁 recommends 后不装 firefox，GNOME/gdm3 等桌面
    主体（Depends）全部照常。真需要浏览器时装 ``firefox-esr`` 类纯
    deb 包，或另配内网 snap 代理。

    代理基址与 ``mirror-selection.primary`` 第一个一致，服务端下发时
    会按客户端网段重写（``_rewrite_console_urls``），无需担心写死 IP。

    **2026-11-13 起这只是兜底**：桌面装机默认走桌面 ISO（菜单条目
    ``url=`` 整块 ISO 进内存，桌面随 casper 的 fsimage-layered squashfs
    一起装），桌面已经在系统里，本条命令第一行 ``dpkg -s ubuntu-desktop``
    就退出——**不写 apt 源、不 update、不装包，零外网**。只有现场没有桌面
    ISO、退回 live-server ISO 的老路才会真正走 apt（那时仍需要外网）。
    """
    proxy = _internal_apt_mirror(base_url) or ""
    if not proxy:
        # 拿不到控制台基址时退回公网镜像：客户端有外网时也能装
        proxy = _PUBLIC_APT_MIRRORS[0]
    # 桌面装机默认走**桌面 ISO**（url= 整块进内存，桌面随 squashfs 一起来），
    # 这一步只在桌面没装上时才动作，因此正常装机全程不碰网络（现场要求）。
    # dpkg -s 已装上 → 直接退出；只有退回 live-server ISO 的老路才需要 apt。
    cmd = (
        "curtin in-target --target=/target -- "
        "sh -c \"dpkg -s ubuntu-desktop >/dev/null 2>&1 && exit 0; "
        f"echo deb {proxy} noble main universe "
        "> /etc/apt/sources.list.d/xibmc-desktop.list "
        "&& apt-get update "
        "&& DEBIAN_FRONTEND=noninteractive apt-get install -y "
        "--no-install-recommends ubuntu-desktop\" || true"
    )
    return "'" + cmd.replace("'", "''") + "'"


def _assemble_early_commands(scripts: list[str]) -> str:
    """把若干段 shell 脚本拼成 YAML 的 early-commands 列表（空列表返回空串）。"""
    entries = [s for s in scripts if s and s.strip()]
    if not entries:
        return ""
    body = "".join(f"    - |\n{_indent_block(s)}\n" for s in entries)
    return ("  # 装机前脚本（擦目标盘签名 + 自动确认，见 unattended.py）\n"
            "  early-commands:\n" + body)


def _indent_block(script: str) -> str:
    """把一段 shell 脚本按 YAML 块标量缩进（6 空格）。

    先去掉各行的公共前导空白：脚本是写在 f-string 里的，自带一层缩进，
    不去掉会叠成 12 空格——shell 不介意，但人读着难受。
    """
    lines = script.splitlines()
    body = [l for l in lines if l.strip()]
    if body:
        common = min(len(l) - len(l.lstrip()) for l in body)
        lines = [l[common:] if l.strip() else "" for l in lines]
    return "\n".join("      " + l if l.strip() else l for l in lines)


def _early_commands_block(extra: dict[str, Any]) -> str:
    """装机前的 early-commands 段：擦目标盘签名 + 确认框自动应答。

    两段互相独立、都可单独关（``extra_params.wipe_disks`` /
    ``extra_params.auto_confirm``），全关时不出 early-commands 键。

    擦盘段（``_auto_confirm_script`` 之前的实现）：

    关掉（``extra_params.wipe_disks=off``）时不留空段。

    为什么需要：反复装机时，上一次被打断的装机会在盘上留下半截分区表 /
    LVM / RAID 元数据。curtin/probert 探测块设备时解析到这种不一致的元数据
    会直接抛异常——现场表现就是 subiquity 报 ``block.probe-fail``、
    "An error occurred. Press enter to start a shell"，装不下去。

    安全边界（擦签名 ≠ 抹数据，但仍然是破坏性操作，所以默认只自动擦
    "唯一一块本机盘"）：

    - ``extra_params.wipe_disks``（默认 ``auto``）：
      - ``auto``：只擦**唯一一块**本机盘（虚拟机/单盘服务器的常见形态）；
        多盘时不擦，避免误伤数据盘；
      - 列表/逗号分隔字符串：只擦列出的设备（如 ``/dev/sda,/dev/nvme0n1``）；
      - ``off`` / ``none`` / ``false``：完全跳过这一步。
    - 只擦本机块设备：跳过 loop / sr / ram / dm / md / zram。
    - 跳过可移动设备（U 盘）和**已挂载**的设备——live 根在 NFS 上，
      本机盘正常不会被挂载，这条是为了防止误伤。
    - 只跑 ``wipefs -a``（擦 magic 签名），不 dd 整盘。
    """
    raw = (extra or {}).get("wipe_disks", "auto")
    if isinstance(raw, str):
        raw = raw.strip()
    if isinstance(raw, bool):
        mode = "auto" if raw else "off"
        devices: list[str] = []
    elif isinstance(raw, str) and raw.lower() in ("off", "none", "false", "no", "0"):
        mode, devices = "off", []
    elif isinstance(raw, str) and raw.lower() in ("auto", "", "on", "true", "yes", "1"):
        mode, devices = "auto", []
    elif isinstance(raw, str):
        mode = "list"
        devices = [d.strip() for d in raw.replace(";", ",").split(",") if d.strip()]
    elif isinstance(raw, (list, tuple)):
        mode = "list"
        devices = [str(d).strip() for d in raw if str(d).strip()]
    else:
        mode, devices = "auto", []

    script = ""
    if mode == "auto" or (mode == "list" and devices):
        if mode == "auto":
            selector = """      # auto 模式：只在"唯一一块本机盘"时擦，多盘就跳过（防误伤数据盘）
      local_disks=""
      for sysdev in /sys/block/*; do
          [ -d "$sysdev" ] || continue
          name=$(basename "$sysdev")
          case "$name" in loop*|sr*|ram*|dm-*|md*|zram*) continue ;; esac
          [ "$(cat "$sysdev/removable" 2>/dev/null || echo 0)" = "1" ] && continue
          [ -b "/dev/$name" ] || continue
          local_disks="$local_disks /dev/$name"
      done
      count=$(echo $local_disks | wc -w)
      if [ "$count" != "1" ]; then
          echo "wipe-disks: 本机盘 $count 块（期望 1），跳过擦除；"
          echo "  需要擦多盘请在机器档案 extra_params.wipe_disks 里显式列出设备"
      fi
      targets="$local_disks\""""
        else:
            selector = "      targets=\"" + " ".join(devices) + "\""

        script = f"""#!/bin/sh
      set -u
{selector}
      wiped=""
      for dev in $targets; do
          [ -b "$dev" ] || continue
          case "$dev" in /dev/loop*|/dev/sr*|/dev/ram*|/dev/dm-*|/dev/md*|/dev/zram*) continue ;; esac
          # 已挂载的盘不碰（live 根在 NFS 上；这条防误伤）
          if grep -q "^$dev " /proc/mounts 2>/dev/null; then
              echo "wipe-disks: $dev 已挂载，跳过"
              continue
          fi
          if wipefs -a "$dev" >/dev/null 2>&1; then
              wiped="$wiped $dev"
          fi
      done
      echo "wipe-disks: 已擦除签名的盘：$wiped"
"""

    entries: list[str] = []
    if script.strip():
        entries.append(script)
    # subiquity「Continue with autoinstall?」确认框自动答 yes（默认开），
    # 与擦盘段互相独立：任一段开着 early-commands 就该出现
    confirm = _auto_confirm_script(extra)
    if confirm.strip():
        entries.append(confirm)
    return _assemble_early_commands(entries)


def _auto_confirm_script(extra: dict[str, Any]) -> str:
    """subiquity「Continue with autoinstall? (yes|no)」确认框的自动应答段。

    为什么需要：无人值守条目靠 ``autoinstall`` 内核参数进自动装机，但
    种子迟到 / ``ds=nocloud-net`` 与版本不匹配等情况下 subiquity 仍会问
    "Continue with autoinstall? (yes|no)"，控制台不人应答就卡到超时——
    现场表现为机器停在一个 yes/no 提示上不动，看着像装死了。

    做法：early-commands 里起一段轮询。VGA 控制台盯 ``/dev/vcs1`` 的
    屏幕缓冲区，提示一出现就 ``printf 'yes\\n' > /dev/tty1``——只在提示
    真的在屏幕上时才写，避免提前喂掉的 yes 被别的读取吃掉；串口控制台
    （内核行带 ``console=ttyS0``）没有 vcs 可看，改成按 2s 节奏往
    ``/dev/ttyS0`` 喂，tty 输入缓冲会 hold 住这行，subiquity 的
    ``input()`` 随后就能读到。

    ``extra_params.auto_confirm`` 可关（默认开）：
    ``off`` / ``none`` / ``false`` / ``no`` / ``0`` / ``False``。
    与 ``wipe_disks`` 相互独立：只关一段不影响另一段。
    """
    raw = (extra or {}).get("auto_confirm", True)
    if isinstance(raw, str):
        raw = raw.strip()
    if isinstance(raw, bool) and not raw:
        return ""
    if isinstance(raw, str) and raw.lower() in ("off", "none", "false", "no", "0"):
        return ""
    return """#!/bin/sh
      set -u
      prompt="Continue with autoinstall"
      tty="/dev/tty1"
      vcs="/dev/vcs1"
      case "$(cat /proc/cmdline 2>/dev/null)" in
          *console=ttyS0*)
              # 串口控制台没有 /dev/vcs 可看，按内核行改喂串口
              tty="/dev/ttyS0"
              vcs=""
              ;;
      esac
      if [ -n "$vcs" ]; then
          # 只在提示真的在屏幕上时才写 yes
          n=0
          while [ "$n" -lt 600 ]; do
              if [ -r "$vcs" ] && grep -a "$prompt" "$vcs" >/dev/null 2>&1; then
                  printf 'yes\\n' > "$tty"
                  echo "auto-confirm: 已在 $tty 回答 yes"
                  exit 0
              fi
              sleep 1
              n=$((n + 1))
          done
          echo "auto-confirm: 600s 内未见确认提示"
      else
          # 串口看不到屏幕：按 2s 节奏喂，tty 输入缓冲会 hold 住这行
          n=0
          while [ "$n" -lt 150 ]; do
              printf 'yes\\n' > "$tty" 2>/dev/null || true
              sleep 2
              n=$((n + 1))
          done
      fi
"""


def _generate_autoinstall_config(
    task_id: str,
    os_info: dict[str, Any],
    hostname: str,
    admin_password: str,
    network: Optional[dict[str, Any]],
    partition: Optional[dict[str, Any]],
    timezone: str,
    extra_params: Optional[dict[str, Any]],
    base_url: str = "",
    persist: bool = True,
    username: str = "",
    mac: str = "",
) -> dict[str, Any]:
    """生成 Ubuntu 22.04+ autoinstall 所需的 user-data（NoCloud 格式）。"""
    extra = extra_params or {}
    
    # 生成密码哈希
    pw_hash = _generate_password_hash(admin_password)
    
    # 网络配置
    network = network or {}
    net_config, mask_ok = _autoinstall_netplan(network, mac)
    if not mask_ok:
        # 掩码写错时按 /24 渲染并在文件里留痕：装错掩码顶多网关不通，
        # 地址写成 ip/255.255.255.0 会让 subiquity 整个装机中断
        net_config = ("# [x_ibmc] 档案里的子网掩码无法解析，已按 /24 渲染；\n"
                      "# 请到「装机工作台 → 机器档案」修正该机器的掩码。\n"
                      + net_config)
    
    # 分区配置：结构化走 storage.config，否则 lvm/direct 二选一
    storage_layout = _autoinstall_storage(_partition_plan(partition))
    
    # 生成 user-data 内容
    # 安装源（source.id）必须显式指定，取 **ubuntu-server-minimal**：
    #   live-server ISO 的 casper/install-sources.yaml 里默认源是
    #   ``ubuntu-server``，``type: fsimage-layered``——curtin 要在只读的 NFS
    #   树上把基础 squashfs 和增量层做 overlay 再抽出来，这一步在
    #   ``netboot=nfs`` 现场会直接崩（表现：curtin extract 之后
    #   "An error occurred. Press enter to start a shell"）。
    #   ``ubuntu-server-minimal`` 是 ``type: fsimage`` 的单层镜像，cp + 解包
    #   一条路走到黑，570MB（未压缩）也比默认的 1GB 小一半，NFS 流量和内存
    #   都省。桌面/额外软件仍由 apt 装，最小基座不影响。
    #   ``extra_params.source_id`` 可覆盖（比如就是想用默认的 ubuntu-server，
    #   或桌面 ISO 上的 ubuntu-desktop / ubuntu-desktop-minimal）。
    # 桌面版（无人值守）为什么走 live-server ISO + apt 装桌面，而**不**用
    # desktop ISO——2026-11-12 现场实证（10GB 内存虚拟机）：
    #   1. 桌面 ISO 的 live 会话开机要先让 snapd 把基础层预置的约 1GB snap
    #      （firefox / gnome-42-2204 / core22 / thunderbird / snap-store /
    #      ubuntu-desktop-bootstrap …）全部种完才能起来；
    #   2. NFS 根下每次挂载/读块都是网络往返，客户端 I/O 被饿死：hung task
    #      刷屏、snapd.service 反复重启、引导停摆（双截图 3 分钟零变化），
    #      服务端 NFS 零错误但吞吐只有几十读/秒——**与内存无关**（该虚拟机
    #      分了 10GB 照样卡）；
    #   3. live-server ISO 只预置 ``snap:subiquity`` + snapd（约 100MB），
    #      几秒种完，安装器直接可用了。
    # 所以桌面由 apt 提供（canonical/autoinstall-desktop 官方示例同款：
    # ``packages: [ubuntu-desktop]``）；控制台 apt 代理（``<基址>/apt/``）已
    # 缓存 ubuntu-desktop 元包及依赖（data/pxe/apt-cache），内网可装。
    # ubuntu-restricted-extras 不要列：它会拉 ttf-mscorefonts-installer，
    # 那个包的 postinst 要交互接受 EULA，autoinstall 下直接卡住不动。
    # os_id 只用于判桌面版：函数签名里没有它，用 os_info 的 id 字段代替
    is_desktop = (bool(os_info.get("desktop"))
                  or "desktop" in str(os_info.get("id") or "").lower())
    packages_block = ""
    # source_id 优先取 source_id，兼容早先文档里的 desktop_source_id。
    # 2026-11-14：桌面条目改走 live-server 引导层（菜单 ubuntu_live_source
    # 重写），安装源与服务器条目同源，默认同样取 ubuntu-server-minimal
    # （单层 fsimage，netboot=nfs 现场不会崩，见上方注释）；桌面栈由
    # late-commands 经 apt 装。确实要用桌面 ISO 引导时才显式传
    # source_id=ubuntu-desktop / ubuntu-desktop-minimal。
    source_id = (str(extra.get("source_id") or "").strip()
                 or str(extra.get("desktop_source_id") or "").strip()
                 or "ubuntu-server-minimal")
    source_block = (f"  # 安装源：单层 fsimage，别用默认的 fsimage-layered（见上方注释）\n"
                    f"  source:\n"
                    f"    id: {source_id}\n")
    # 额外软件包：默认按桌面/服务器给一份；机器档案的
    # ``extra_params.packages`` 可以整表覆盖（列表或逗号分隔字符串）。
    # 桌面默认带 ubuntu-desktop 元包——它是 apt 阶段的大头（约 2GB、两千个包），
    # 内网镜像慢或不可达时装机就卡在 curthooks 的 installing-kernel 之后的
    # 下载阶段；这时把它换成内网可达的小集合（或先不装桌面）就能继续。
    custom_packages = extra.get("packages")
    if isinstance(custom_packages, str):
        custom_packages = [p.strip() for p in custom_packages.replace(";", ",").split(",") if p.strip()]
    if isinstance(custom_packages, (list, tuple)) and custom_packages:
        packages_block = ("  packages:\n"
                          + "".join(f"    - {str(p).strip()}\n"
                                    for p in custom_packages if str(p).strip()))
    elif is_desktop:
        # 桌面版**不列 ubuntu-desktop 元包**：它不在 live-server ISO 里，而
        # netboot=NFS 环境下目标系统的 apt 源是 file:/cdrom（subiquity 的
        # mirror-selection 只写进探测用的临时 overlay，没写进 /target），
        # 列了必报 "Unable to locate package" 退 100、装机失败。
        # 桌面改由 late-commands 从控制台 apt 代理显式安装，
        # 见 _desktop_install_command。
        packages_block = ("""  packages:
    - openssh-server
    - curl
    - wget
    - vim
""")
    wipe_block = _early_commands_block(extra)
    # 强制重启兜底（默认开）：live 环境关机挂死时保证机器一定重启进目标系统
    watchdog_block = _reboot_watchdog_block(extra)
    # snapd 种子屏蔽：桌面版必加（预置约 1GB snap，离线种子必败拖住开机/关机）；
    # 服务器版只预置 subiquity，不加。``extra_params.keep_snapd_seeded`` 可保留原行为
    keep_seed = _keep_snapd_seeded(extra)
    target_snapd_block = "" if keep_seed else (("    - " + _target_snapd_mask_command() + chr(10)) if is_desktop else "")
    # 2026-11-14：桌面条目改走 live-server 引导层后，**不再生成顶层 bootcmd**。
    # 那一段（mask/stop snapd.seeded + 抑制 apport）是桌面 ISO live 会话的
    # 专用保护——桌面会话要种约 1GB 预置 snap，内网失败崩给 apport 弹框。
    # 服务器 live 层只种 snap:subiquity + snapd（约 100MB、秒级），没有这个
    # 问题；而在 live 里 mask/stop snapd.seeded 会干扰 snap 版 subiquity 与
    # cloud-init 的 snap-seeded 等待，autoinstall  handing 断给 subiquity——
    # 现场表现就是装机前停在 "Continue with autoinstall? (yes|no)"。
    # 目标系统的 snapd 屏蔽仍由 late-commands（target_snapd_block）负责。
    bootcmd_block = ""
    # 桌面包显式安装（仅桌面版）：绕开 netboot=NFS 下 mirror 只写临时
    # overlay 导致 "Unable to locate package ubuntu-desktop" 的坑
    desktop_install_line = (f"    - {_desktop_install_command(base_url)}\n"
                            if is_desktop else "")
    content = f"""#cloud-config
{bootcmd_block}autoinstall:
  version: 1
{source_block}  hostname: {hostname}
  username: {username or 'ubuntu'}
  password: "{pw_hash}"
  locale: {extra.get('locale', 'en_US.UTF-8')}
  keyboard:
    layout: {extra.get('keyboard', 'us')}
  timezone: {timezone}
  # 自动更新：只认 security / all（**没有 none**，传 none 会以
  # "Malformed autoinstall in 'updates' section" 直接失败）。
  # 默认 security，同时用 apt 段把「自动下载安装更新」关掉、late-commands
  # 里禁掉 unattended-upgrades——否则内网 PXE 装机时 subiquity 的
  # run_unattended_upgrades 会去 security.ubuntu.com 拉更新，取不到就长时间
  # 卡在最后一步（现场表现：装完不重启、屏幕停在 downloading and installing
  # security updates）。要真的装安全更新就把下面两项去掉。
  updates: {_updates_value(extra)}
  # apt：内网/离线 PXE 装机。
  #
  # 1) mirror-selection.primary 显式列镜像，subiquity 会依次探测、选第一个
  #    可用的。**第一候选是控制台自己的 apt 反向代理**（``<基址>/apt/``）：
  #    PXE 网段通常没有外网出口，而 packages 里的包（桌面版必有
  #    ubuntu-desktop，约 2GB）不在 live-server ISO 里，客户端出不去网时
  #    ``curtin system-install --download-only`` 会退 100、装机直接失败；
  #    控制台代取后客户端只要可达控制台就行（代理已缓存该元包及依赖）。
  #    默认配置（country-mirror + archive.ubuntu.com）的问题：country-mirror
  #    依赖 geoip 查询（即使 geoip:false 这个查询照样发，最多等 10 秒），
  #    archive.ubuntu.com 在国内又慢。装内核阶段要拉几十个包，现场表现就是
  #    长时间卡在 installing kernel 不动。
  # 2) security 口袋必须显式指到快镜像。subiquity 的 autoinstall 参考里
  #    **没有** disable_suites / disable_components 这两个键（官方文档查实，
  #    出现次数为 0），传了会被忽略——想靠禁口袋关更新是无效的。
  #    而 updates 只认 security / all（没有 none，传 none 会以
  #    "Malformed autoinstall in 'updates' section" 直接失败），所以装完的
  #    run_unattended_upgrades 这一步必然执行。能做的就是把它的源也指到快
  #    镜像，让它尽快跑完，而不是卡在 "installing security updates" 不动。
  # 3) geoip:false：不做国家镜像选择。
  # 4) fallback:offline-install：所有镜像都不可用时退回 url= 下发的 ISO。
  # 5) download_updates/upgrade:false：装完不自动升级。
  apt:
    # 传给 curtin 的 apt 配置原样落进 target 的
    # /etc/apt/apt.conf.d/94curtin-config（curtin apt_config 的 conf 键），
    # 在 configure_apt 阶段生效——正好在装包之前。
    # 为什么需要：装包走控制台 apt 代理（PXE 客户端没有外网出口），大包
    # （linux-firmware 464MB、内核模块 108MB）要下一两分钟；apt 默认
    # Acquire::http::Timeout 120s，慢一点就 "Timeout reached" 退 100。
    conf: |
      Acquire::http::Timeout "600";
      Acquire::https::Timeout "600";
      Acquire::Retries "5";
    mirror-selection:
      primary:
{_apt_mirror_lines(extra, base_url)}    security:
      - arches: [amd64, i386]
        uri: "{_security_mirror(extra, base_url)}"
    geoip: false
    fallback: offline-install
    download_updates: false
    upgrade: false
{packages_block}{net_config}
{storage_layout}
  identity:
    hostname: {hostname}
    username: {username or 'ubuntu'}
    password: "{pw_hash}"
{wipe_block}  late-commands:
    - {_install_done_late_command(hostname, base_url)}
    - 'curtin in-target --target=/target -- sh -c "systemctl disable --now unattended-upgrades.service apt-daily.service apt-daily-upgrade.service 2>/dev/null; rm -f /etc/apt/apt.conf.d/20auto-upgrades" || true'
    - {_cdrom_fstab_cleanup_command()}
    - {_live_env_cdrom_mask_command()}
    - {_live_env_snapd_mask_command()}
{target_snapd_block}{watchdog_block}{desktop_install_line}    - 'echo "Installation completed at $(date)" > /target/root/install.log'
"""
    
    # 保存配置文件
    config_path = UNATTENDED_DIR / f"{task_id}_user-data"
    if persist:
        config_path.write_text(content, encoding="utf-8")
    
    # 生成访问 URL（使用动态选择的 base_url）
    url_prefix = base_url or _default_base_url()
    config_url = f"{url_prefix}/api/unattended/{task_id}"
    
    # 生成启动参数
    boot_parameter = f"autoinstall ds=nocloud-net;s={config_url}/"
    
    return {
        "task_id": task_id,
        "config_type": "autoinstall",
        "config_path": str(config_path),
        "config_url": config_url,
        "config_content": content,
        "boot_parameter": boot_parameter,
    }


# ESXi 的 kickstart 与 RHEL 系同名不同物：它是 VMware 安装器（weasel）的
# 脚本，指令集完全独立（vmaccepteula / install --firstdisk --novmfsondisk /
# reboot）。用 RHEL 那套 %packages 语法写会被安装器直接拒绝。
ESXI_KICKSTART_TEMPLATE = r"""# Kickstart file for ${os_name}
# Generated by x_ibmc

# 接受许可协议（不写这条安装器会停在 EULA 界面）
vmaccepteula

# 安装到第一块找到的磁盘；--novmfsondisk 避免把 VMFS 数据盘当成安装目标
install --firstdisk --novmfsondisk --ignoressmart

# 键盘与 root 口令
keyboard '${keyboard}'
rootpw --iscrypted ${root_password_hash}

# 网络：业务网静态地址（DHCP 时留空即可，安装器默认走 DHCP）
${network_config}

# 时区
${timezone_config}

# 重启：装完必须重启，否则停在安装完成界面
reboot

# 装完在目标系统里执行的脚本（可选）
${post_script}
"""


def _generate_esxi_kickstart(
    task_id: str,
    os_info: dict[str, Any],
    hostname: str,
    admin_password: str,
    network: Optional[dict[str, Any]],
    partition: Optional[dict[str, Any]],
    timezone: str,
    extra_params: Optional[dict[str, Any]],
    base_url: str = "",
    persist: bool = True,
    username: str = "",
) -> dict[str, Any]:
    """生成 VMware ESXi 的 kickstart（weasel 脚本）。"""
    extra = extra_params or {}
    net = network or {}
    dhcp = str(net.get("dhcp", True)).lower() in ("1", "true", "yes", "on")
    if dhcp or not net.get("ip"):
        network_config = "# DHCP：不写 network 指令，安装器默认从 DHCP 取地址"
    else:
        network_config = (
            f"network --bootproto=static --ip={net.get('ip')} "
            f"--netmask={net.get('mask') or '255.255.255.0'} "
            f"--gateway={net.get('gateway') or ''} "
            f"--nameserver={net.get('dns') or net.get('dns1') or '8.8.8.8'} "
            f"--hostname={hostname}")

    content = Template(ESXI_KICKSTART_TEMPLATE).safe_substitute(
        os_name=os_info.get("name") or "VMware ESXi",
        keyboard=extra.get("keyboard", "us"),
        root_password_hash=_generate_password_hash(admin_password),
        network_config=network_config,
        timezone_config=f"timezone '{timezone}'",
        post_script=extra.get("post_script", ""),
    )

    config_path = UNATTENDED_DIR / f"{task_id}_ks.cfg"
    if persist:
        config_path.write_text(content, encoding="utf-8")

    url_prefix = base_url or _default_base_url()
    return {
        "task_id": task_id,
        "config_type": "kickstart",
        "config_path": str(config_path),
        "config_url": f"{url_prefix}/api/unattended/{task_id}",
        "config_content": content,
        "boot_parameter": f"ks={url_prefix}/api/unattended/{task_id}",
    }


def _generate_autoyast_config(
    task_id: str,
    os_info: dict[str, Any],
    hostname: str,
    admin_password: str,
    network: Optional[dict[str, Any]],
    partition: Optional[dict[str, Any]],
    timezone: str,
    extra_params: Optional[dict[str, Any]],
    base_url: str = "",
    persist: bool = True,
    username: str = "",
) -> dict[str, Any]:
    """生成 SUSE AutoYaST 配置（简化版本）。"""
    # AutoYaST 配置较为复杂，这里提供基本框架
    from . import partition as partition_mod
    partitioning = partition_mod.render_autoyast(
        partition_mod.normalize(partition or {}))
    partitioning_block = (partitioning + "\n") if partitioning else ""
    extra = extra_params or {}
    username = str(username or extra.get("username") or "").strip()

    users = [f"""    <user>
      <username>root</username>
      <user_password>{admin_password}</user_password>
      <encrypted config:type="boolean">false</encrypted>
    </user>"""]
    if username:
        users.append(f"""    <user>
      <username>{username}</username>
      <user_password>{admin_password}</user_password>
      <encrypted config:type="boolean">false</encrypted>
    </user>""")

    content = f"""<?xml version="1.0"?>
<!DOCTYPE profile>
<profile xmlns="http://www.suse.com/1.0/yast2ns" xmlns:config="http://www.suse.com/1.0/yast2ns">
  <general>
    <mode>
      <confirm config:type="boolean">false</confirm>
    </mode>
  </general>
  <networking>
    <dns>
      <hostname>{hostname}</hostname>
    </dns>
  </networking>
{partitioning_block}  <users config:type="list">
{chr(10).join(users)}
  </users>
  <timezone>
    <timezone>{timezone}</timezone>
  </timezone>
</profile>
"""
    
    config_path = UNATTENDED_DIR / f"{task_id}_autoyast.xml"
    if persist:
        config_path.write_text(content, encoding="utf-8")
    
    # 生成访问 URL（使用动态选择的 base_url）
    url_prefix = base_url or _default_base_url()
    config_url = f"{url_prefix}/api/unattended/{task_id}"
    boot_parameter = f"autoyast={config_url}"
    
    return {
        "task_id": task_id,
        "config_type": "autoyast",
        "config_path": str(config_path),
        "config_url": config_url,
        "config_content": content,
        "boot_parameter": boot_parameter,
    }


def get_unattended_config(task_id: str) -> Optional[dict[str, Any]]:
    """获取无人值守配置。"""
    # 查找配置文件
    for config_file in UNATTENDED_DIR.glob(f"{task_id}_*"):
        content = config_file.read_text(encoding="utf-8")
        
        # 确定配置类型
        if config_file.suffix == ".xml" and "Autounattend" in config_file.name:
            config_type = "autounattend"
            content_type = "application/xml"
        elif config_file.suffix == ".cfg" and "ks" in config_file.name:
            config_type = "kickstart"
            content_type = "text/plain"
        elif config_file.suffix == ".cfg" and "preseed" in config_file.name:
            config_type = "preseed"
            content_type = "text/plain"
        elif config_file.suffix == ".xml" and "autoyast" in config_file.name:
            config_type = "autoyast"
            content_type = "application/xml"
        elif config_file.name.endswith("_user-data") or config_file.name.endswith("_autoinstall.yaml"):
            config_type = "autoinstall"
            content_type = "text/plain"
        else:
            continue
        
        return {
            "task_id": task_id,
            "config_type": config_type,
            "config_path": str(config_file),
            "config_content": content,
            "content_type": content_type,
        }
    
    return None


def list_unattended_configs() -> list[dict[str, Any]]:
    """列出所有无人值守配置。"""
    configs = []
    for config_file in UNATTENDED_DIR.glob("*_*"):
        task_id = config_file.stem.rsplit("_", 1)[0]
        config_type = config_file.name.split("_", 1)[1].split(".")[0]
        
        configs.append({
            "task_id": task_id,
            "config_type": config_type,
            "config_path": str(config_file),
            "created_at": config_file.stat().st_mtime,
        })
    
    return sorted(configs, key=lambda x: x["created_at"], reverse=True)


def delete_unattended_config(task_id: str) -> bool:
    """删除无人值守配置。"""
    deleted = False
    for config_file in UNATTENDED_DIR.glob(f"{task_id}_*"):
        config_file.unlink()
        deleted = True
    return deleted
