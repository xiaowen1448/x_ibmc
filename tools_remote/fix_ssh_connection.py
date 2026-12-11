#!/usr/bin/env python3
"""
服务器连接诊断和修复脚本
"""

import paramiko
import sys

def test_connection(host, port, username, password, timeout=10):
    """测试 SSH 连接"""
    print(f"\n尝试连接: {username}@{host}:{port}")
    
    try:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            hostname=host,
            port=port,
            username=username,
            password=password,
            timeout=timeout,
            banner_timeout=timeout,
            auth_timeout=timeout
        )
        
        print(f"✓ 连接成功！")
        
        # 执行一些基本命令
        stdin, stdout, stderr = client.exec_command('whoami')
        whoami = stdout.read().decode().strip()
        print(f"  当前用户: {whoami}")
        
        stdin, stdout, stderr = client.exec_command('hostname')
        hostname = stdout.read().decode().strip()
        print(f"  主机名: {hostname}")
        
        stdin, stdout, stderr = client.exec_command('ip addr show | grep "inet " | grep -v "127.0.0.1"')
        ip_info = stdout.read().decode().strip()
        print(f"  IP 地址: {ip_info}")
        
        # 检查 SSH 配置
        print("\n检查 SSH 配置...")
        stdin, stdout, stderr = client.exec_command('echo "admin1" | sudo -S grep -E "^(PasswordAuthentication|PermitRootLogin)" /etc/ssh/sshd_config')
        ssh_config = stdout.read().decode().strip()
        print(f"  SSH 配置: {ssh_config}")
        
        # 检查用户列表
        print("\n检查用户列表...")
        stdin, stdout, stderr = client.exec_command('echo "admin1" | sudo -S grep -E "^(dell|admin1):" /etc/passwd')
        users = stdout.read().decode().strip()
        print(f"  用户: {users}")
        
        # 检查防火墙状态
        print("\n检查防火墙状态...")
        stdin, stdout, stderr = client.exec_command('echo "admin1" | sudo -S ufw status 2>/dev/null || echo "UFW not installed"')
        fw_status = stdout.read().decode().strip()
        print(f"  防火墙: {fw_status}")
        
        client.close()
        return True
        
    except paramiko.AuthenticationException:
        print(f"✗ 认证失败：用户名或密码错误")
        return False
    except paramiko.SSHException as e:
        print(f"✗ SSH 连接错误：{str(e)}")
        return False
    except Exception as e:
        print(f"✗ 连接失败：{str(e)}")
        return False

def fix_ssh_connection(host, port, username, password):
    """修复 SSH 连接"""
    print(f"\n尝试修复 SSH 连接...")
    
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
        
        print("✓ 连接成功，开始修复...")
        
        # 1. 确保密码登录启用
        print("\n1. 启用密码登录...")
        commands = [
            'echo "admin1" | sudo -S sed -i "s/^#*PasswordAuthentication.*/PasswordAuthentication yes/" /etc/ssh/sshd_config',
            'echo "admin1" | sudo -S sed -i "s/^#*PermitRootLogin.*/PermitRootLogin yes/" /etc/ssh/sshd_config',
        ]
        
        for cmd in commands:
            stdin, stdout, stderr = client.exec_command(cmd)
            stdout.channel.recv_exit_status()
        
        # 2. 重启 SSH 服务
        print("2. 重启 SSH 服务...")
        stdin, stdout, stderr = client.exec_command('echo "admin1" | sudo -S systemctl restart sshd')
        stdout.channel.recv_exit_status()
        
        # 3. 确保防火墙允许 SSH
        print("3. 配置防火墙...")
        stdin, stdout, stderr = client.exec_command('echo "admin1" | sudo -S ufw allow 22/tcp 2>/dev/null || true')
        stdout.channel.recv_exit_status()
        
        # 4. 检查并修复用户
        print("4. 检查用户状态...")
        stdin, stdout, stderr = client.exec_command('echo "admin1" | sudo -S id dell 2>/dev/null && echo "dell exists" || echo "dell not found"')
        dell_status = stdout.read().decode().strip()
        print(f"  dell 用户: {dell_status}")
        
        stdin, stdout, stderr = client.exec_command('echo "admin1" | sudo -S id admin1 2>/dev/null && echo "admin1 exists" || echo "admin1 not found"')
        admin1_status = stdout.read().decode().strip()
        print(f"  admin1 用户: {admin1_status}")
        
        # 如果 dell 用户不存在但 admin1 存在，创建 dell 用户
        if "dell not found" in dell_status and "admin1 exists" in admin1_status:
            print("  创建 dell 用户...")
            stdin, stdout, stderr = client.exec_command('echo "admin1" | sudo -S useradd -m -s /bin/bash dell')
            stdout.channel.recv_exit_status()
            stdin, stdout, stderr = client.exec_command('echo "admin1" | sudo -S bash -c "echo \'dell:admin1\' | chpasswd"')
            stdout.channel.recv_exit_status()
            stdin, stdout, stderr = client.exec_command('echo "admin1" | sudo -S usermod -aG sudo dell')
            stdout.channel.recv_exit_status()
            print("  ✓ dell 用户已创建")
        
        print("\n✓ 修复完成！")
        client.close()
        return True
        
    except Exception as e:
        print(f"✗ 修复失败：{str(e)}")
        return False

if __name__ == "__main__":
    HOST = "192.168.10.90"
    PORT = 22
    
    print("=" * 60)
    print("服务器连接诊断和修复工具")
    print("=" * 60)
    print(f"目标服务器: {HOST}")
    
    # 尝试不同的用户名和密码组合
    credentials = [
        ("dell", "admin1"),      # 新密码
        ("admin1", "admin1"),    # 新用户名和新密码
        ("dell", "dell"),        # 旧密码
        ("root", "admin1"),      # root 用户
    ]
    
    connected = False
    working_creds = None
    
    for username, password in credentials:
        if test_connection(HOST, PORT, username, password):
            connected = True
            working_creds = (username, password)
            break
    
    if connected:
        print(f"\n✓ 找到可用的凭据: {working_creds[0]}/{working_creds[1]}")
        
        # 尝试修复 SSH 配置
        fix_ssh_connection(HOST, PORT, working_creds[0], working_creds[1])
    else:
        print("\n✗ 所有凭据都无法连接")
        print("\n可能的原因:")
        print("1. SSH 服务未运行")
        print("2. 防火墙阻止了 SSH 连接")
        print("3. 用户名或密码已更改")
        print("4. SSH 配置禁用了密码登录")
        print("\n建议:")
        print("- 如果有物理访问权限，通过控制台登录")
        print("- 如果有其他管理员账户，使用那个账户登录")
        print("- 检查服务器的网络配置")
    
    print("\n" + "=" * 60)
