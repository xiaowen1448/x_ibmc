"""测试浪潮 ISBMC 虚拟媒体挂载功能"""

import asyncio
import sys
from pathlib import Path

# 脚本已移入 tests/ 子目录，需把项目根加入搜索路径才能导入 xibmc 包
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc.adapters.vendors import InspurAdapter
from xibmc import config

async def test_inspur_virtual_media():
    """测试浪潮 ISBMC 虚拟媒体操作"""
    
    # 配置信息（需要根据实际情况修改）
    bmc_record = {
        "id": "test-inspur-001",
        "name": "Test Inspur Server",
        "host": "192.168.1.100",  # 修改为实际的浪潮 BMC IP
        "vendor": "inspur",
        "username": "admin",      # 修改为实际的用户名
        "password": "admin",      # 修改为实际的密码
        "port": 443,
        "tags": ["test"]
    }
    
    iso_url = "http://192.168.1.50:8787/media/iso/test.iso"  # 修改为实际的 ISO URL
    
    print("=" * 60)
    print("浪潮 ISBMC 虚拟媒体挂载测试")
    print("=" * 60)
    
    adapter = InspurAdapter(bmc_record, bmc_record["password"])
    
    try:
        print("\n[1/4] 连接到 BMC...")
        await adapter.connect()
        print("✓ 连接成功")
        
        print("\n[2/4] 获取系统信息...")
        info = await adapter.get_info()
        print(f"✓ 型号: {info.get('model', 'Unknown')}")
        print(f"✓ 序列号: {info.get('serial', 'Unknown')}")
        print(f"✓ 电源状态: {info.get('power_state', 'Unknown')}")
        
        print("\n[3/4] 挂载 ISO 到虚拟媒体...")
        print(f"   ISO URL: {iso_url}")
        await adapter.mount_media(iso_url)
        print("✓ 挂载成功")
        
        print("\n[4/4] 卸载虚拟媒体...")
        await adapter.unmount_media()
        print("✓ 卸载成功")
        
        print("\n" + "=" * 60)
        print("测试完成！所有操作成功。")
        print("=" * 60)
        
    except Exception as e:
        print(f"\n✗ 测试失败: {e}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        await adapter.close()
    
    return True

if __name__ == "__main__":
    # 检查是否提供了命令行参数
    if len(sys.argv) >= 4:
        # 使用命令行参数
        host = sys.argv[1]
        username = sys.argv[2]
        password = sys.argv[3]
        iso_url = sys.argv[4] if len(sys.argv) > 4 else "http://192.168.1.50:8787/media/iso/test.iso"
        
        print(f"使用参数: host={host}, username={username}")
        
        # 修改测试函数中的配置
        async def test_with_params():
            bmc_record = {
                "id": "test-inspur-001",
                "name": "Test Inspur Server",
                "host": host,
                "vendor": "inspur",
                "username": username,
                "password": password,
                "port": 443,
                "tags": ["test"]
            }
            
            adapter = InspurAdapter(bmc_record, password)
            
            try:
                print("\n[1/4] 连接到 BMC...")
                await adapter.connect()
                print("✓ 连接成功")
                
                print("\n[2/4] 获取系统信息...")
                info = await adapter.get_info()
                print(f"✓ 型号: {info.get('model', 'Unknown')}")
                print(f"✓ 序列号: {info.get('serial', 'Unknown')}")
                print(f"✓ 电源状态: {info.get('power_state', 'Unknown')}")
                
                print("\n[3/4] 挂载 ISO 到虚拟媒体...")
                print(f"   ISO URL: {iso_url}")
                await adapter.mount_media(iso_url)
                print("✓ 挂载成功")
                
                print("\n[4/4] 卸载虚拟媒体...")
                await adapter.unmount_media()
                print("✓ 卸载成功")
                
                print("\n" + "=" * 60)
                print("测试完成！所有操作成功。")
                print("=" * 60)
                return True
                
            except Exception as e:
                print(f"\n✗ 测试失败: {e}")
                import traceback
                traceback.print_exc()
                return False
            finally:
                await adapter.close()
        
        result = asyncio.run(test_with_params())
        sys.exit(0 if result else 1)
    else:
        print("用法: python test_inspur_vm.py <BMC_IP> <username> <password> [iso_url]")
        print("示例: python test_inspur_vm.py 192.168.1.100 admin admin")
        print("\n运行默认测试...")
        result = asyncio.run(test_inspur_virtual_media())
        sys.exit(0 if result else 1)
