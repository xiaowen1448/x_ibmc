from xibmc.os_hardware import build_hardware


def test_os_hardware_contains_models_and_serial_numbers():
    system = {
        "hostname": "gpu-node",
        "hardware": """Handle 0x0001, DMI type 1, 27 bytes
System Information
        Manufacturer: Huawei
        Product Name: 2288H V5
        Serial Number: SYS-123
        UUID: uuid-123
        SKU Number: 0228HV5

Handle 0x0002, DMI type 2, 15 bytes
Base Board Information
        Manufacturer: Huawei
        Product Name: 2216
        Serial Number: BOARD-456
        Part Number: 03122VNA

Handle 0x0003, DMI type 0, 24 bytes
BIOS Information
        Vendor: Huawei
        Version: 7.25
""",
        "cpu": """Handle 0x0004, DMI type 4, 48 bytes
Processor Information
        Socket Designation: CPU1
        Manufacturer: Intel
        Version: Intel Xeon Platinum 8462Y+
        Serial Number: CPU-SERIAL-1
        Part Number: CPU-PART-1
        Core Count: 32
        Thread Count: 64
        Status: Populated, Enabled
""",
        "memory": """Handle 0x0005, DMI type 17, 92 bytes
Memory Device
        Locator: DIMM1
        Manufacturer: Huawei
        Part Number: MEM-PART-1
        Serial Number: MEM-SERIAL-1
        Size: 64 GB
        Speed: 4400 MT/s
        Type: DDR4
""",
        "disk": "nvme0n1 disk MU330 123456 3840755982336 0 nvme Micron 1.0 none wwn-1\n",
        "gpu": "0, NVIDIA H20-3e, GPU-SERIAL-1, GPU-uuid-1, 0000:18:00.0, 580.167.08, 96.00.3e.00.01, 143771, 0, 45, 200, 1980\n",
    }
    hardware = build_hardware(system, {})
    assert hardware["product_name"] == "2288H V5"
    assert hardware["serial"] == "SYS-123"
    assert hardware["mainboard_model"] == "2216"
    assert hardware["mainboard_serial"] == "BOARD-456"
    assert hardware["processors"][0]["serial"] == "CPU-SERIAL-1"
    assert hardware["dimms"][0]["serial"] == "MEM-SERIAL-1"
    assert hardware["disks"][0]["serial"] == "123456"
    assert hardware["gpus"][0]["serial"] == "GPU-SERIAL-1"
