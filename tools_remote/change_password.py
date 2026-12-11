#!/usr/bin/env python3
"""
SSH 密码修改脚本
连接到远程服务器并修改用户密码
"""

import paramiko
import time
import sys

def change_ssh_password(host, port, username, old_password, new_password):
    """
    通过 SSH 连接并修改密码
    
    Args:
        host: 服务器 IP 地址
        port: SSH 端口
        username: 用户名
        old_password: 当前密码
        new_password: 新密码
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
            password=old_password,
            timeout=10
        )
        
        print(f"✓ 成功连接到服务器 {host}")
        print(f"✓ 用户 {username} 登录成功")
        
        # 创建交互式 shell
        channel = client.invoke_shell()
        time.sleep(1)
        
        # 清空初始输出
        if channel.recv_ready():
            channel.recv(65535)
        
        # 执行 passwd 命令
        print(f"\n正在修改密码...")
        channel.send(f"passwd\n")
        time.sleep(2)
        
        # 读取输出
        output = ""
        if channel.recv_ready():
            output = channel.recv(65535).decode('utf-8', errors='ignore')
            print(output)
        
        # 输入当前密码
        if "current" in output.lower() or "旧" in output or "password" in output.lower():
            channel.send(f"{old_password}\n")
            time.sleep(2)
            
            output = ""
            if channel.recv_ready():
                output = channel.recv(65535).decode('utf-8', errors='ignore')
                print(output)
        
        # 输入新密码
        if "new" in output.lower() or "新" in output or "password" in output.lower():
            channel.send(f"{new_password}\n")
            time.sleep(2)
            
            output = ""
            if channel.recv_ready():
                output = channel.recv(65535).decode('utf-8', errors='ignore')
                print(output)
        
        # 确认新密码
        if "Retype" in output or "重复" in output or "again" in output.lower():
            channel.send(f"{new_password}\n")
            time.sleep(2)
            
            output = ""
            if channel.recv_ready():
                output = channel.recv(65535).decode('utf-8', errors='ignore')
                print(output)
        
        # 检查是否成功
        if "success" in output.lower() or "成功" in output or "updated" in output.lower():
            print(f"\n✓ 密码修改成功！")
            print(f"  用户名: {username}")
            print(f"  新密码: {new_password}")
            result = True
        else:
            print(f"\n✗ 密码修改可能失败，请检查输出")
            result = False
        
        # 关闭连接
        channel.close()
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
        return False

if __name__ == "__main__":
    # 服务器配置
    HOST = "192.168.10.90"
    PORT = 22
    USERNAME = "dell"
    OLD_PASSWORD = "dell"
    NEW_PASSWORD = "admin1"
    
    print("=" * 60)
    print("SSH 密码修改工具")
    print("=" * 60)
    print(f"目标服务器: {HOST}")
    print(f"用户名: {USERNAME}")
    print(f"操作: 修改密码")
    print("=" * 60)
    
    # 执行密码修改
    success = change_ssh_password(
        host=HOST,
        port=PORT,
        username=USERNAME,
        old_password=OLD_PASSWORD,
        new_password=NEW_PASSWORD
    )
    
    print("\n" + "=" * 60)
    if success:
        print("任务完成：密码已成功修改")
    else:
        print("任务失败：请检查错误信息")
    print("=" * 60)
    
    sys.exit(0 if success else 1)
