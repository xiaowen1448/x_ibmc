"""按 ISO 目录批量生成无人值守应答文件（写入 data/pxe/unattended）。

为什么需要这个脚本：菜单条目是按**家族**猜应答文件名的
（``centos.ks`` / ``fedora-41.ks`` / ``user-data`` / ``autounattend.xml`` /
``ks.cfg`` …），文件不存在时条目只能交互式安装。逐个在页面上渲染再下载太慢，
这里按当前 ISO 目录一把生成齐。

命名规则与 ``menu._guess_unattended`` / ``menu_template._guess_unattended``
的候选表严格对齐，否则生成了也匹配不上：

- kickstart 系（centos/rocky/alma/fedora/openeuler/kylin）→ ``<家族>.ks``，
  带版本的再补一份 ``<os_type>-<version>.ks``；
- autoinstall 系（ubuntu）→ ``user-data``，版本化 ``ubuntu-<version>-user-data``，
  桌面版 ``ubuntu-desktop-user-data``；
- preseed 系（debian）→ ``preseed.cfg``，桌面版 ``debian-desktop.preseed.cfg``；
- autoyast 系（suse/opensuse）→ ``autoyast.xml``；
- ESXi → ``ks.cfg`` / ``esxi.ks``（VMware weasel 脚本，不是 RHEL kickstart）；
- Windows → ``autounattend.xml`` + ``windows-autounattend.xml``。

用法::

    python tools_pxe/seed_answer_files.py            # 生成/刷新
    python tools_pxe/seed_answer_files.py --dry-run  # 只列出将写哪些文件
    python tools_pxe/seed_answer_files.py --force    # 覆盖已存在的文件
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from xibmc import unattended                                    # noqa: E402
from xibmc.pxe_local import iso_catalog                         # noqa: E402
from xibmc.pxe_local.service import UNATTENDED_ROOT             # noqa: E402

# 家族 → (os_id, 生成的应答文件名列表)。
# os_id 用 catalog 里该家族的代表版本；文件名必须能被 _guess_unattended 命中。
FAMILY_PLAN: dict[str, tuple[str, tuple[str, ...]]] = {
    "centos": ("centos-7.9", ("centos.ks",)),
    "rocky": ("rocky-9", ("rocky.ks",)),
    "alma": ("almalinux-9", ("alma.ks",)),
    "fedora": ("fedora-41", ("fedora.ks",)),
    "openeuler": ("openeuler-22.03", ("openeuler.ks",)),
    "kylin": ("kylin-v10", ("kylin.ks",)),
    "ubuntu": ("ubuntu-24.04", ("user-data", "ubuntu-24.04-user-data")),
    # 注意：ubuntu-desktop **不能**再写 user-data。菜单里 ubuntu（服务器）
    # 家族的候选表第一个就是 user-data，桌面版把它覆盖掉之后，服务器条目会
    # 拿到桌面版应答文件——autoinstall 里没有 source.id，subiquity 装默认的
    # desktop-minimal 源再 apt 拉 ubuntu-desktop 元包，服务器上直接卡死。
    "ubuntu-desktop": ("ubuntu-24.04-desktop",
                       ("ubuntu-desktop-user-data",)),
    "debian": ("debian-12", ("preseed.cfg",)),
    "debian-desktop": ("debian-12-desktop", ("debian-desktop.preseed.cfg",)),
    "opensuse": ("opensuse-15.6", ("autoyast.xml",)),
    "sles": ("sles-15", ("autoyast.xml",)),
    "esxi": ("esxi-7.0u3", ("ks.cfg", "esxi.ks")),
    "windows": ("win-11", ("autounattend.xml", "windows-autounattend.xml")),
    "windows-server": ("win-srv-2022", ("windows-autounattend.xml",)),
}

# 生成用的占位网络/主机名：这些是**家族级兜底文件**，真正的按机器渲染走
# /pxe/user-data（带序列号）。这里给 DHCP，避免把某个现场的静态 IP 写死。
NETWORK = {"dhcp": True}
HOSTNAME = "xibmc-node"


def main() -> int:
    parser = argparse.ArgumentParser(description="按 ISO 目录批量生成无人值守应答文件")
    parser.add_argument("--dry-run", action="store_true", help="只列出将写哪些文件")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的文件")
    args = parser.parse_args()

    catalog = iso_catalog.ISOCatalog()
    present = {rec.os_family for rec in catalog.list_isos()}
    # 目录里有、但计划表里没提到的家族：明确报出来，别静默漏掉
    unknown = sorted(f for f in present if f and f not in FAMILY_PLAN)
    if unknown:
        print(f"[提示] 这些家族没有应答文件模板，暂不生成：{'、'.join(unknown)}")

    UNATTENDED_ROOT.mkdir(parents=True, exist_ok=True)
    written, skipped, failed = [], [], []
    for family in sorted(present):
        plan = FAMILY_PLAN.get(family)
        if not plan:
            continue
        os_id, filenames = plan
        for name in filenames:
            target = UNATTENDED_ROOT / name
            if target.exists() and not args.force:
                skipped.append(name)
                continue
            if args.dry_run:
                print(f"[dry-run] {family:16} -> {name}")
                continue
            try:
                result = unattended.generate_unattended_config(
                    os_id=os_id, hostname=HOSTNAME,
                    admin_password="ChangeMe#2026", network=NETWORK,
                    partition={"method": "automatic"},
                    timezone="Asia/Shanghai", persist=False)
                content = result.get("config_content") or ""
                if not content.strip():
                    raise RuntimeError("渲染结果为空")
                target.write_text(content, encoding="utf-8")
                written.append(name)
                print(f"[OK] {family:16} -> {name}（{len(content)} 字节，"
                      f"{result.get('config_type')}）")
            except Exception as exc:  # noqa: BLE001 - 单个家族失败不阻塞其余
                failed.append((family, name, str(exc)))
                print(f"[FAIL] {family:16} -> {name}：{exc}")

    print()
    print(f"写入 {len(written)} 个，跳过 {len(skipped)} 个（已存在），"
          f"失败 {len(failed)} 个")
    if skipped:
        print(f"已存在（加 --force 可覆盖）：{'、'.join(skipped)}")
    if failed:
        for family, name, err in failed:
            print(f"  失败：{family}/{name}：{err}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
