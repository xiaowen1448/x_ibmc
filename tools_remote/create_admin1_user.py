#!/usr/bin/env python3
"""
创建 admin1 用户并设置密码
"""

import paramiko
import sys

def create_admin1_user(host, port, username, password):
    """创建 admin1 用户"""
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
        print(f"✓ 使用用户 {username} 登录")
        
        # 1. 创建 admin1 用户
        print("\n1. 创建 admin1 用户...")
        stdin, stdout, stderr = client.exec_command(
            f'echo "{password}" | sudo -S useradd -m -s /bin/bash -g admin1 admin1'
        )
        exit_status = stdout.channel.recv_exit_status()
        error = stderr.read().decode().strip()
        
        if exit_status == 0:
            print("✓ admin1 用户创建成功")
        else:
            if "already exists" in error:
                print("⚠ admin1 用户已存在")
            else:
                print(f"✗ 创建失败: {error}")
                client.close()
                return False
        
        # 2. 设置密码
        print("\n2. 设置 admin1 用户密码...")
        stdin, stdout, stderr = client.exec_command(
            f'echo "{password}" | sudo -S bash -c "echo \'admin1:admin1\' | chpasswd"'
        )
        exit_status = stdout.channel.recv_exit_status()
        
        if exit_status == 0:
            print("✓ 密码设置成功")
        else:
            print("✗ 密码设置失败")
            client.close()
            return False
        
        # 3. 添加到 sudo 组
        print("\n3. 添加 admin1 到 sudo 组...")
        stdin, stdout, stderr = client.exec_command(
            f'echo "{password}" | sudo -S usermod -aG sudo admin1'
        )
        exit_status = stdout.channel.recv_exit_status()
        
        if exit_status == 0:
            print("✓ 已添加到 sudo 组")
        else:
            print("⚠ 添加到 sudo 组失败")
        
        # 4. 验证用户信息
        print("\n4. 验证用户信息...")
        stdin, stdout, stderr = client.exec_command('id admin1')
        user_info = stdout.read().decode().strip()
        print(f"   {user_info}")
        
        # 5. 测试 admin1 用户登录
        print("\n5. 测试 admin1 用户登录...")
        client.close()
        
        # 尝试用 admin1 登录
        try:
            test_client = paramiko.SSHClient()
            test_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            test_client.connect(
                hostname=host,
                port=port,
                username='admin1',
                password='admin1',
                timeout=10
            )
            print("✓ admin1 用户可以成功登录")
            
            # 测试 sudo 权限
            stdin, stdout, stderr = test_client.exec_command(
                'echo "admin1" | sudo -S whoami'
            )
            sudo_test = stdout.read().decode().strip()
            if sudo_test == 'root':
                print("✓ admin1 用户具有 sudo 权限")
            else:
                print("⚠ admin1 用户 sudo 权限可能有问题")
            
            test_client.close()
            
        except Exception as e:
            print(f"✗ admin1 用户登录测试失败: {str(e)}")
            return False
        
        print("\n" + "=" * 60)
        print("✓ 用户创建完成！")
        print("=" * 60)
        print(f"用户名: admin1")
        print(f"密码: admin1")
        print(f"服务器: {host}")
        print("=" * 60)
        
        return True
        
    except Exception as e:
        print(f"\n✗ 发生错误：{str(e)}")
        import traceback
        traceback.print_exc()
        return False

if __name__ == "__main__":
    HOST = "192.168.10.90"
    PORT = 22
    USERNAME = "dell"
    PASSWORD = "admin1"
    
    print("=" * 60)
    print("创建 admin1 用户工具")
    print("=" * 60)
    print(f"目标服务器: {HOST}")
    print(f"使用账户: {USERNAME}/{PASSWORD}")
    print("创建用户: admin1/admin1")
    print("=" * 60)
    
    success = create_admin1_user(
        host=HOST,
        port=PORT,
        username=USERNAME,
        password=PASSWORD
    )
    
    sys.exit(0 if success else 1)
