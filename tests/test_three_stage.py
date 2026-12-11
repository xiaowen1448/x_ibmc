"""
三阶段安装功能测试脚本

测试流程：
1. 测试 RAID 脚本生成
2. 测试预启动环境脚本生成
3. 测试 PXE 配置生成
4. 测试无人值守配置生成
5. 测试完整三阶段安装流程
"""

import asyncio
import httpx
from pathlib import Path

# 服务地址
BASE_URL = "http://127.0.0.1:8787/api"


async def test_raid_script_generation():
    """测试 RAID 脚本生成"""
    print("\n=== 测试 1: RAID 脚本生成 ===")
    
    async with httpx.AsyncClient() as client:
        # 创建 RAID 配置
        raid_config = {
            "level": "5",
            "drives": ["0:0", "0:1", "0:2", "0:3"],
            "volume_name": "TestRAID",
            "jbod_mode": False,
        }
        
        response = await client.post(
            f"{BASE_URL}/preos/raid-scripts",
            json={
                "hostname": "test-server",
                "raid_config": raid_config,
            }
        )
        
        if response.status_code == 200:
            result = response.json()
            print(f"✓ RAID 脚本创建成功")
            print(f"  - 脚本 ID: {result['script_id']}")
            print(f"  - 脚本 URL: {result['script_url']}")
            print(f"  - RAID 级别: {raid_config['level']}")
            print(f"  - 磁盘数量: {len(raid_config['drives'])}")
            return result['script_id']
        else:
            print(f"✗ RAID 脚本创建失败: {response.text}")
            return None


async def test_preos_script_generation():
    """测试预启动环境脚本生成"""
    print("\n=== 测试 2: 预启动环境脚本生成 ===")
    
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{BASE_URL}/preos/boot-scripts",
            json={
                "hostname": "test-server",
                "remote_scripts_url": "http://192.168.1.100:8787/api/preos/scripts",
                "network_config": {
                    "dhcp": True,
                },
                "wait_for_raid_init": True,
                "set_boot_to_disk": True,
            }
        )
        
        if response.status_code == 200:
            result = response.json()
            print(f"✓ 预启动环境脚本创建成功")
            print(f"  - 脚本 ID: {result['script_id']}")
            print(f"  - 脚本 URL: {result['script_url']}")
            return result['script_id']
        else:
            print(f"✗ 预启动环境脚本创建失败: {response.text}")
            return None


async def test_pxe_config_generation():
    """测试 PXE 配置生成"""
    print("\n=== 测试 3: PXE 配置生成 ===")
    
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{BASE_URL}/preos/pxe-config",
            json={
                "kernel": "vmlinuz",
                "initrd": "initrd.img",
                "append": "root=live:CDLABEL=LINUX_PE",
            }
        )
        
        if response.status_code == 200:
            result = response.json()
            print(f"✓ PXE 配置创建成功")
            print(f"  - 配置路径: {result['config_path']}")
            print(f"  - 配置内容:")
            print(f"    {result['config_content'][:200]}...")
            return True
        else:
            print(f"✗ PXE 配置创建失败: {response.text}")
            return False


async def test_unattended_config_generation():
    """测试无人值守配置生成"""
    print("\n=== 测试 4: 无人值守配置生成 ===")
    
    async with httpx.AsyncClient() as client:
        # 测试 Ubuntu 22.04 (preseed)
        response = await client.post(
            f"{BASE_URL}/unattended/configs",
            json={
                "os_id": "ubuntu-22.04",
                "hostname": "test-server",
                "admin_password": "TestPass123",
                "network": {
                    "dhcp": True,
                },
                "timezone": "Asia/Shanghai",
            }
        )
        
        if response.status_code == 200:
            result = response.json()
            print(f"✓ 无人值守配置创建成功")
            print(f"  - 配置 ID: {result['config_id']}")
            print(f"  - 配置类型: {result['config_type']}")
            print(f"  - 配置 URL: {result['config_url']}")
            print(f"  - 启动参数: {result['boot_parameter']}")
            return result['config_id']
        else:
            print(f"✗ 无人值守配置创建失败: {response.text}")
            return None


async def ensure_test_bmc(client):
    """保证 smoke 用的 BMC 存在，返回其 id。

    以前这里直接用不存在的 "test-bmc-001"：接口先返回 200 建好任务，
    再在后台任务里抛 "BMC 记录不存在"，而 create_task 的返回值被丢掉，
    只在服务日志里留一句 Task exception was never retrieved，
    页面上完全看不出原因。现在先建档，任务才能真的跑起来。
    """
    smoke_host = "127.0.0.1"
    listed = await client.get(f"{BASE_URL}/bmcs")
    if listed.status_code == 200:
        for item in listed.json():
            if item.get("host") == smoke_host:
                return item["id"]

    # 注意：POST /bmcs 不接受调用方指定的 id，实际 id 要以响应为准
    created = await client.post(f"{BASE_URL}/bmcs", json={
        "name": "smoke-test-bmc",
        "host": smoke_host,
        "vendor": "mock",
        "username": "admin",
        "password": "admin",
    })
    if created.status_code not in (200, 201):
        print(f"✗ 无法创建测试 BMC：{created.status_code} {created.text}")
        return None
    return created.json()["id"]


async def test_three_stage_install_task():
    """测试三阶段安装任务创建"""
    print("\n=== 测试 5: 三阶段安装任务创建 ===")
    
    async with httpx.AsyncClient() as client:
        bmc_id = await ensure_test_bmc(client)
        if not bmc_id:
            return None

        response = await client.post(
            f"{BASE_URL}/three-stage-install",
            json={
                "bmc_ids": [bmc_id],
                "hostname": "test-server",
                "os_id": "ubuntu-22.04",
                
                # 预启动环境配置
                "pe_iso_name": "linux_pe.iso",
                "pe_kernel": "vmlinuz",
                "pe_initrd": "initrd.img",
                "pe_append": "root=live:CDLABEL=LINUX_PE",
                "pe_timeout": 600,
                
                # RAID 配置
                "raid_config": {
                    "level": "5",
                    "drives": ["0:0", "0:1", "0:2", "0:3"],
                    "volume_name": "RAID_Volume",
                    "jbod_mode": False,
                },
                "wait_for_raid_init": True,
                
                # 操作系统安装配置
                "iso_name": "ubuntu-22.04.3-live-server-amd64.iso",
                "admin_password": "Admin@123",
                "network": {
                    "dhcp": True,
                },
                "timezone": "Asia/Shanghai",
                
                # 安装后清理
                "auto_cleanup": False,
                "cleanup_delay": 1800,
            }
        )
        
        if response.status_code == 200:
            result = response.json()
            print(f"✓ 三阶段安装任务创建成功")
            print(f"  - 任务 ID: {result['id']}")
            print(f"  - 任务状态: {result['status']}")
            print(f"  - 目标 BMC: {result['targets']}")
            return result['id']
        else:
            print(f"✗ 三阶段安装任务创建失败: {response.text}")
            return None


async def list_scripts():
    """列出所有脚本"""
    print("\n=== 列出所有脚本 ===")
    
    async with httpx.AsyncClient() as client:
        # 列出 RAID 脚本
        response = await client.get(f"{BASE_URL}/preos/raid-scripts")
        if response.status_code == 200:
            result = response.json()
            print(f"✓ RAID 脚本数量: {result['count']}")
            for script in result['scripts']:
                print(f"  - {script['script_id']}: {script['hostname']}")
        
        # 列出引导脚本
        response = await client.get(f"{BASE_URL}/preos/boot-scripts")
        if response.status_code == 200:
            result = response.json()
            print(f"✓ 引导脚本数量: {result['count']}")
            for script in result['scripts']:
                print(f"  - {script['script_id']}: {script['hostname']}")


async def list_tasks():
    """列出所有任务"""
    print("\n=== 列出所有任务 ===")
    
    async with httpx.AsyncClient() as client:
        response = await client.get(f"{BASE_URL}/tasks/three-stage")
        if response.status_code == 200:
            result = response.json()
            print(f"✓ 三阶段安装任务数量: {len(result)}")
            for task in result:
                print(f"  - {task['id']}: {task['status']} ({task['progress']}%)")


async def main():
    """主测试函数"""
    print("=" * 60)
    print("三阶段安装功能测试")
    print("=" * 60)
    
    # 执行测试
    raid_script_id = await test_raid_script_generation()
    preos_script_id = await test_preos_script_generation()
    await test_pxe_config_generation()
    unattended_config_id = await test_unattended_config_generation()
    task_id = await test_three_stage_install_task()
    
    # 列出资源
    await list_scripts()
    await list_tasks()
    
    print("\n" + "=" * 60)
    print("测试完成")
    print("=" * 60)
    
    # 返回创建的测试资源 ID
    return {
        "raid_script_id": raid_script_id,
        "preos_script_id": preos_script_id,
        "unattended_config_id": unattended_config_id,
        "task_id": task_id,
    }


if __name__ == "__main__":
    result = asyncio.run(main())
    print("\n创建的测试资源:")
    for key, value in result.items():
        print(f"  {key}: {value}")
