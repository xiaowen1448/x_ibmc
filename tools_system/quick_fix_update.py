#!/usr/bin/env python3
"""快速修复 dpkg 锁并完成系统更新"""

import paramiko
import time

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect("192.168.10.90", username="admin1", password="admin1", timeout=30)

# 设置命令超时
client.get_transport().set_keepalive(30)

print("1. 终止卡住的 apt 进程...")
stdin, stdout, stderr = client.exec_command("echo 'admin1' | sudo -S pkill -9 apt", timeout=10)
stdout.channel.recv_exit_status()
time.sleep(2)

print("2. 清理 dpkg 锁...")
stdin, stdout, stderr = client.exec_command(
    "echo 'admin1' | sudo -S rm -f /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/cache/apt/archives/lock",
    timeout=10
)
stdout.channel.recv_exit_status()

print("3. 重新配置 dpkg...")
stdin, stdout, stderr = client.exec_command("echo 'admin1' | sudo -S dpkg --configure -a", timeout=60)
stdout.channel.recv_exit_status()

print("4. 安装 net-tools...")
stdin, stdout, stderr = client.exec_command("echo 'admin1' | sudo -S apt install -y net-tools", timeout=60)
output = stdout.read().decode()
print(output)

print("5. 更新系统...")
stdin, stdout, stderr = client.exec_command("echo 'admin1' | sudo -S apt upgrade -y", timeout=300)
output = stdout.read().decode()
print(output[:500] if len(output) > 500 else output)

print("6. 验证安装...")
stdin, stdout, stderr = client.exec_command("ifconfig --version", timeout=10)
output = stdout.read().decode()
print(output)

client.close()
print("\n✓ 完成！")
