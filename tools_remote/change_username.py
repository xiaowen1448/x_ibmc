#!/usr/bin/env python3
"""
SSH 用户名修改脚本（先终止用户进程）
连接到远程服务器，终止用户进程后修改用户名
"""

import paramiko
import time
import sys

def change_username_with_kill(host, port, username, password, new_username):
    """
    通过 SSH 连接，终止用户进程后修改用户名
    
    Args:
        host: 服务器 IP 地址
        port: SSH 端口
        username: 当前用户名
        password: 密码（用于 sudo）
        new_username: 新用户名
    """
    print(f"正在连接到服务器 {host}:{port}...")
    
    try:
        # 创建 SSH 客户端
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        
        # 连接到服务器
        client.connect(
            hostname=host,
            port=port,
            username=username,
            password=password,
            timeout=10
        )
        
        print(f"✓ 成功连接到服务器 {host}")
        print(f"✓ 用户 {username} 登录成功")
        
        # 步骤1: 终止用户的所有进程
        print(f"\n步骤 1: 终止用户 {username} 的所有进程...")
        kill_cmd = f"echo '{password}' | sudo -S pkill -u {username} 2>/dev/null || true"
        stdin, stdout, stderr = client.exec_command(kill_cmd, get_pty=True)
        time.sleep(2)
        output = stdout.read().decode('utf-8', errors='ignore').strip()
        if output:
            print(f"输出: {output}")
        
        # 等待进程终止
        print("等待进程终止...")
        time.sleep(3)
        
        # 步骤2: 修改用户名
        print(f"\n步骤 2: 修改用户名从 {username} 到 {new_username}...")
        usermod_cmd = f"echo '{password}' | sudo -S usermod -l {new_username} {username}"
        stdin, stdout, stderr = client.exec_command(usermod_cmd, get_pty=True)
        time.sleep(2)
        output = stdout.read().decode('utf-8', errors='ignore').strip()
        error = stderr.read().decode('utf-8', errors='ignore').strip()
        
        if output:
            print(f"输出: {output}")
        if error and "password" not in error.lower():
            print(f"错误: {error}")
        
        # 检查是否成功
        if "already in use" in error.lower() or "currently used" in error.lower():
            print(f"✗ 用户 {username} 仍在使用中，无法修改")
            client.close()
            return False
        
        # 步骤3: 修改家目录
        print(f"\n步骤 3: 修改家目录...")
        homedir_cmd = f"echo '{password}' | sudo -S usermod -d /home/{new_username} -m {new_username}"
        stdin, stdout, stderr = client.exec_command(homedir_cmd, get_pty=True)
        time.sleep(2)
        output = stdout.read().decode('utf-8', errors='ignore').strip()
        if output:
            print(f"输出: {output}")
        
        # 步骤4: 修改组名（可选）
        print(f"\n步骤 4: 修改组名...")
        groupmod_cmd = f"echo '{password}' | sudo -S groupmod -n {new_username} {username} 2>/dev/null || true"
        stdin, stdout, stderr = client.exec_command(groupmod_cmd, get_pty=True)
        time.sleep(2)
        output = stdout.read().decode('utf-8', errors='ignore').strip()
        if output:
            print(f"输出: {output}")
        
        # 验证修改结果
        print(f"\n验证修改结果...")
        stdin, stdout, stderr = client.exec_command(f"id {new_username}")
        output = stdout.read().decode('utf-8').strip()
        
        if new_username in output:
            print(f"✓ 用户名修改成功！")
            print(f"  新用户: {new_username}")
            print(f"  密码: {password}")
            print(f"\n用户信息: {output}")
            result = True
        else:
            print(f"✗ 用户名修改可能失败")
            # 尝试查看原用户是否还存在
            stdin, stdout, stderr = client.exec_command(f"id {username}")
            old_output = stdout.read().decode('utf-8').strip()
            if username in old_output:
                print(f"原用户 {username} 仍然存在")
            result = False
        
        # 关闭连接
        client.close()
        print(f"\n✓ 已断开与服务器的连接")
        
        return result
        
    except paramiko.AuthenticationException:
        print(f"\n✗ 认证失败：用户名或密码错误")
        return False
    except paramiko.SSHException as e:
        print(f"\n✗ SSH 连接错误：{str(e)}")
        return False
    except Exception as e:
        print(f"\n✗ 发生错误：{str(e)}")
        import traceback
        traceback.print_exc()
        return False

if __name__ == "__main__":
    # 服务器配置
    HOST = "192.168.10.90"
    PORT = 22
    USERNAME = "dell"
    PASSWORD = "admin1"
    NEW_USERNAME = "admin1"
    
    print("=" * 60)
    print("SSH 用户名修改工具（先终止进程）")
    print("=" * 60)
    print(f"目标服务器: {HOST}")
    print(f"当前用户名: {USERNAME}")
    print(f"新用户名: {NEW_USERNAME}")
    print("=" * 60)
    
    # 执行用户名修改
    success = change_username_with_kill(
        host=HOST,
        port=PORT,
        username=USERNAME,
        password=PASSWORD,
        new_username=NEW_USERNAME
    )
    
    print("\n" + "=" * 60)
    if success:
        print("任务完成：用户名已成功修改")
        print(f"新的登录凭据: {NEW_USERNAME} / {PASSWORD}")
    else:
        print("任务失败：请检查错误信息")
    print("=" * 60)
    
    sys.exit(0 if success else 1)
