"""tools_pxe/seed_answer_files.py 的家族 → 应答文件映射回归测试。

桌面家族曾经也写 ``user-data``，而 ubuntu（服务器）家族的候选表第一个就是
``user-data``——被覆盖后服务器条目会拿到桌面版应答文件：autoinstall 里没有
``source.id``，subiquity 装默认的 desktop-minimal 源再 apt 拉 ubuntu-desktop
元包，服务器上直接卡死。
"""

from __future__ import annotations

import pytest

tools_pxe = pytest.importorskip("tools_pxe")


def _filenames(family: str) -> tuple[str, ...]:
    from tools_pxe.seed_answer_files import FAMILY_PLAN
    return FAMILY_PLAN[family][1]


def test_ubuntu_desktop_does_not_claim_the_generic_user_data():
    assert "user-data" not in _filenames("ubuntu-desktop")


def test_ubuntu_server_family_owns_the_generic_user_data():
    assert "user-data" in _filenames("ubuntu")


def test_family_plans_do_not_collide_on_the_same_filename():
    """Ubuntu 家族内部：桌面/服务器不能认领同一个应答文件名。

    只查 ubuntu 家族——``autoyast.xml``（opensuse/sles）、
    ``windows-autounattend.xml``（windows/windows-server）是既有的有意共享，
    两个家族写同一份内容，菜单的候选表按家族分别命中。
    """
    from tools_pxe.seed_answer_files import FAMILY_PLAN

    seen: dict[str, str] = {}
    collisions = []
    for family in ("ubuntu", "ubuntu-desktop"):
        _os_id, names = FAMILY_PLAN[family]
        for name in names:
            if name in seen and seen[name] != family:
                collisions.append(f"{name}: {seen[name]} / {family}")
            seen[name] = family
    assert not collisions, "应答文件名被多个家族认领：" + "; ".join(collisions)
