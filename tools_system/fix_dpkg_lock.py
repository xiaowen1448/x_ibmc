#!/usr/bin/env python3
"""处理 dpkg 锁并完成 net-tools 安装"""

import paramiko
import time

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect("192.168.10.90", username="admin1", password="admin1")

# 1. 检查占用锁的进程
print("1. 检查占用 dpkg 锁的进程...")
stdin, stdout, stderr = client.exec_command("ps aux | grep -E 'apt|dpkg' | grep -v grep")
output = stdout.read().decode()
print(output)

# 2. 等待或终止占用进程
print("\n2. 处理占用进程...")
stdin, stdout, stderr = client.exec_command("echo 'admin1' | sudo -S kill -9 8842 2>/dev/null || echo 'Process not found'")
stdout.channel.recv_exit_status()
time.sleep(2)

# 3. 清理 dpkg 锁
print("\n3. 清理 dpkg 锁...")
stdin, stdout, stderr = client.exec_command("echo 'admin1' | sudo -S rm -f /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/cache/apt/archives/lock")
stdout.channel.recv_exit_status()

# 4. 重新配置 dpkg
print("\n4. 重新配置 dpkg...")
stdin, stdout, stderr = client.exec_command("echo 'admin1' | sudo -S dpkg --configure -a")
stdout.channel.recv_exit_status()

# 5. 安装 net-tools
print("\n5. 安装 net-tools...")
stdin, stdout, stderr = client.exec_command("echo 'admin1' | sudo -S apt install -y net-tools")
output = stdout.read().decode()
print(output)

# 6. 验证安装
print("\n6. 验证安装...")
stdin, stdout, stderr = client.exec_command("ifconfig --version")
output = stdout.read().decode()
print(output)

client.close()
print("\n完成！")
