#!/usr/bin/env python3
"""检查 PXE 服务端状态"""

import paramiko

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect("192.168.10.90", username="admin1", password="admin1", timeout=30)

print("=" * 60)
print("PXE 服务端状态检查")
print("=" * 60)

# 检查服务状态
services = {
    "dnsmasq": "DHCP 服务",
    "tftpd-hpa": "TFTP 服务", 
    "apache2": "HTTP 服务"
}

print("\n服务状态:")
for service, desc in services.items():
    stdin, stdout, stderr = client.exec_command(f"systemctl is-active {service}")
    status = stdout.read().decode().strip()
    symbol = "✓" if status == "active" else "✗"
    print(f"  {symbol} {desc} ({service}): {status}")

# 检查端口监听
print("\n端口监听:")
stdin, stdout, stderr = client.exec_command("echo 'admin1' | sudo -S ss -tulpn | grep -E ':(53|67|68|69|80)' | grep -v grep")
ports = stdout.read().decode().strip()
print(ports if ports else "  无相关端口监听")

# 检查 PXE 配置文件
print("\nPXE 配置文件:")
stdin, stdout, stderr = client.exec_command("cat /var/lib/tftpboot/pxelinux.cfg/default")
config = stdout.read().decode().strip()
print(config if config else "  配置文件不存在")

# 检查 TFTP 根目录
print("\nTFTP 根目录内容:")
stdin, stdout, stderr = client.exec_command("ls -la /var/lib/tftpboot/")
tftp_files = stdout.read().decode().strip()
print(tftp_files if tftp_files else "  目录为空")

# 检查 HTTP 根目录
print("\nHTTP 根目录内容:")
stdin, stdout, stderr = client.exec_command("ls -la /var/www/html/xibmc/")
http_files = stdout.read().decode().strip()
print(http_files if http_files else "  目录为空")

# 检查无人值守配置
print("\n无人值守配置文件:")
stdin, stdout, stderr = client.exec_command("ls -la /var/www/html/xibmc/unattended/")
unattended_files = stdout.read().decode().strip()
print(unattended_files if unattended_files else "  目录为空")

# 检查 DHCP 租约
print("\nDHCP 租约:")
stdin, stdout, stderr = client.exec_command("cat /var/lib/misc/dnsmasq.leases 2>/dev/null || echo '无租约记录'")
leases = stdout.read().decode().strip()
print(leases if leases else "  无租约记录")

# 检查磁盘空间
print("\n磁盘空间:")
stdin, stdout, stderr = client.exec_command("df -h /var/lib/tftpboot /var/www/html")
disk = stdout.read().decode().strip()
print(disk)

client.close()
print("\n" + "=" * 60)
print("检查完成")
print("=" * 60)
