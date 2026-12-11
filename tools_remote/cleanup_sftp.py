#!/usr/bin/env python3
"""
清理 /sftp 目录
1. 卸载所有 /sftp 相关的挂载点
2. 删除 /sftp 目录
3. 清理 LVM 配置
"""

import paramiko
import sys

def cleanup_sftp(host, port, username, password):
    """清理 /sftp 目录"""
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
        
        # 1. 查看所有 /sftp 相关的挂载点
        print("\n1. 查看 /sftp 相关的挂载点...")
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S mount | grep /sftp'
        )
        mounts = stdout.read().decode().strip()
        if mounts:
            print("找到以下挂载点:")
            print(mounts)
        else:
            print("没有找到 /sftp 相关的挂载点")
        
        # 2. 卸载所有 /sftp 相关的挂载点
        print("\n2. 卸载所有 /sftp 挂载点...")
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S umount -l /sftp/chroot/*/* 2>/dev/null || true'
        )
        stdout.channel.recv_exit_status()
        
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S umount -l /sftp/chroot/*/  2>/dev/null || true'
        )
        stdout.channel.recv_exit_status()
        
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S umount -l /sftp/*          2>/dev/null || true'
        )
        stdout.channel.recv_exit_status()
        
        # 等待卸载完成
        import time
        time.sleep(2)
        
        # 验证是否还有挂载点
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S mount | grep /sftp'
        )
        remaining = stdout.read().decode().strip()
        if remaining:
            print("⚠ 仍有挂载点:")
            print(remaining)
            print("尝试强制卸载...")
            stdin, stdout, stderr = client.exec_command(
                'echo "admin1" | sudo -S umount -f /sftp/chroot/*/* 2>/dev/null || true'
            )
            stdout.channel.recv_exit_status()
            time.sleep(2)
        else:
            print("✓ 所有挂载点已卸载")
        
        # 3. 删除 /sftp 目录
        print("\n3. 删除 /sftp 目录...")
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S rm -rf /sftp'
        )
        exit_status = stdout.channel.recv_exit_status()
        error = stderr.read().decode().strip()
        
        if exit_status == 0:
            print("✓ /sftp 目录已删除")
        else:
            print(f"⚠ 删除时出现警告: {error}")
        
        # 4. 验证删除结果
        print("\n4. 验证删除结果...")
        stdin, stdout, stderr = client.exec_command(
            'ls -la /sftp 2>&1 || echo "/sftp 目录不存在"'
        )
        result = stdout.read().decode().strip()
        print(f"   {result}")
        
        # 5. 检查 lsblk
        print("\n5. 检查 lsblk 输出...")
        stdin, stdout, stderr = client.exec_command(
            'lsblk | grep -E "(sftp|ubuntu--vg)" || echo "没有 sftp 相关的挂载"'
        )
        lsblk_result = stdout.read().decode().strip()
        if lsblk_result:
            print("⚠ lsblk 仍显示:")
            print(lsblk_result)
        else:
            print("✓ lsblk 显示正常")
        
        # 6. 清理 LVM（如果需要）
        print("\n6. 检查 LVM 配置...")
        stdin, stdout, stderr = client.exec_command(
            'echo "admin1" | sudo -S lvdisplay | grep -A 5 "ubuntu--vg-ubuntu--lv"'
        )
        lv_info = stdout.read().decode().strip()
        if lv_info:
            print("找到 LVM 逻辑卷:")
            print(lv_info)
            print("\n提示: 如果需要删除 LVM 卷，请手动执行:")
            print("  sudo lvremove /dev/ubuntu-vg/ubuntu-lv")
        else:
            print("没有找到相关的 LVM 配置")
        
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
    print("清理 /sftp 目录工具")
    print("=" * 60)
    print(f"目标服务器: {HOST}")
    print(f"使用账户: {USERNAME}/{PASSWORD}")
    print("=" * 60)
    
    success = cleanup_sftp(
        host=HOST,
        port=PORT,
        username=USERNAME,
        password=PASSWORD
    )
    
    print("\n" + "=" * 60)
    if success:
        print("✓ 清理完成！")
    else:
        print("✗ 清理失败，请检查错误信息")
    print("=" * 60)
    
    sys.exit(0 if success else 1)
