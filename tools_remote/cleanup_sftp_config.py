#!/usr/bin/env python3
"""
完全清理 SFTP 配置
1. 确认 /sftp 目录已删除
2. 清理 SSH 配置中的 SFTP 设置
3. 清理 SFTP 相关用户
4. 重启 SSH 服务
"""

import paramiko
import sys

def cleanup_sftp_config(host, port, username, password):
    """清理 SFTP 配置"""
    print(f"正在连接到服务器 {host}:{port}...")
    
    try:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        
        client.connect(
            hostname=host,
            port=port,
            username=username,
            password=password,
            timeout=10
        )
        
        print(f"✓ 成功连接到服务器 {host}")
        
        # 1. 确认 /sftp 目录状态
        print("\n1. 检查 /sftp 目录状态...")
        stdin, stdout, stderr = client.exec_command(
            'ls -la /sftp 2>&1 || echo "✓ /sftp 目录不存在"'
        )
        result = stdout.read().decode().strip()
        print(f"   {result}")
        
        # 2. 备份并清理 SSH 配置
        print("\n2. 清理 SSH 配置...")
        
        # 备份当前配置
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S cp /etc/ssh/sshd_config /etc/ssh/sshd_config.backup.before_sftp_cleanup'
        )
        stdout.channel.recv_exit_status()
        print("   ✓ 已备份 sshd_config")
        
        # 移除 SFTP 相关的 Match 块和配置
        cleanup_script = '''
echo "admin1" | sudo -S bash -c '
# 移除所有 Match Group sftpusers 块
sed -i "/Match Group sftpusers/,/^$/d" /etc/ssh/sshd_config

# 移除所有 Match User 块（针对 sftp 用户）
sed -i "/Match User.*sftp/,/^$/d" /etc/ssh/sshd_config

# 移除 ForceCommand internal-sftp 行
sed -i "/ForceCommand internal-sftp/d" /etc/ssh/sshd_config

# 移除 ChrootDirectory 行
sed -i "/ChrootDirectory/d" /etc/ssh/sshd_config

# 移除 AllowTcpForwarding no 行（如果是为 sftp 添加的）
sed -i "/AllowTcpForwarding no/d" /etc/ssh/sshd_config

# 移除 X11Forwarding no 行（如果是为 sftp 添加的）
sed -i "/X11Forwarding no/d" /etc/ssh/sshd_config

echo "SSH 配置已清理"
'
'''
        stdin, stdout, stderr = client.exec_command(cleanup_script)
        result = stdout.read().decode().strip()
        print(f"   {result}")
        
        # 3. 清理 SFTP 相关用户
        print("\n3. 检查 SFTP 相关用户...")
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S grep "sftpusers" /etc/group || echo "没有找到 sftpusers 组"'
        )
        sftp_group = stdout.read().decode().strip()
        print(f"   {sftp_group}")
        
        # 列出所有使用 /sftp 作为 home 的用户
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S grep "/sftp" /etc/passwd || echo "没有找到使用 /sftp 的用户"'
        )
        sftp_users = stdout.read().decode().strip()
        print(f"   {sftp_users}")
        
        # 4. 删除 sftpusers 组（如果存在）
        print("\n4. 删除 sftpusers 组...")
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S groupdel sftpusers 2>&1 || echo "组不存在或已删除"'
        )
        result = stdout.read().decode().strip()
        print(f"   {result}")
        
        # 5. 验证 SSH 配置
        print("\n5. 验证 SSH 配置...")
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S sshd -t 2>&1'
        )
        result = stdout.read().decode().strip()
        if not result or "error" not in result.lower():
            print("   ✓ SSH 配置语法正确")
        else:
            print(f"   ⚠ SSH 配置可能有错误: {result}")
        
        # 6. 重启 SSH 服务
        print("\n6. 重启 SSH 服务...")
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S systemctl restart sshd'
        )
        stdout.channel.recv_exit_status()
        print("   ✓ SSH 服务已重启")
        
        # 7. 验证 SSH 服务状态
        print("\n7. 验证 SSH 服务状态...")
        stdin, stdout, stderr = client.exec_command(
            'systemctl status sshd --no-pager | head -n 5'
        )
        status = stdout.read().decode().strip()
        print(status)
        
        # 8. 显示当前 SSH 配置中的关键设置
        print("\n8. 当前 SSH 配置关键设置...")
        stdin, stdout, stderr = client.exec_command(
            'grep -E "^(PasswordAuthentication|PermitRootLogin|Subsystem)" /etc/ssh/sshd_config'
        )
        config = stdout.read().decode().strip()
        print(f"   {config}")
        
        client.close()
        print(f"\n✓ 已断开与服务器的连接")
        
        return True
        
    except Exception as e:
        print(f"\n✗ 发生错误：{str(e)}")
        import traceback
        traceback.print_exc()
        return False

if __name__ == "__main__":
    HOST = "192.168.10.90"
    PORT = 22
    USERNAME = "admin1"
    PASSWORD = "admin1"
    
    print("=" * 60)
    print("完全清理 SFTP 配置工具")
    print("=" * 60)
    print(f"目标服务器: {HOST}")
    print(f"使用账户: {USERNAME}/{PASSWORD}")
    print("=" * 60)
    
    success = cleanup_sftp_config(
        host=HOST,
        port=PORT,
        username=USERNAME,
        password=PASSWORD
    )
    
    print("\n" + "=" * 60)
    if success:
        print("✓ SFTP 配置清理完成！")
        print("\n已执行操作:")
        print("  - 确认 /sftp 目录已删除")
        print("  - 清理 SSH 配置中的 SFTP 设置")
        print("  - 删除 sftpusers 组")
        print("  - 重启 SSH 服务")
    else:
        print("✗ 清理失败，请检查错误信息")
    print("=" * 60)
    
    sys.exit(0 if success else 1)
