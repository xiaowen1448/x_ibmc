#!/usr/bin/env python3
"""清理不再需要的软件包"""

import paramiko

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect("192.168.10.90", username="admin1", password="admin1", timeout=30)

print("清理不再需要的软件包...")
stdin, stdout, stderr = client.exec_command(
    "echo 'admin1' | sudo -S apt autoremove -y",
    timeout=120
)

output = stdout.read().decode()
print(output)

# 验证清理结果
print("\n验证系统状态...")
stdin, stdout, stderr = client.exec_command("df -h /", timeout=10)
disk_info = stdout.read().decode()
print(f"磁盘使用情况:\n{disk_info}")

client.close()
print("\n✓ 清理完成！")
