"""无人值守脚本「装机前擦除目标盘签名」的回归测试。

背景：反复装机时，上一次被打断的装机会在盘上留下半截分区表 / LVM / RAID
元数据，curtin/probert 探测块设备时解析到不一致的元数据会直接抛异常——
现场表现就是 subiquity 报 ``block.probe-fail``、装机在 curthooks 之前崩掉。
所以在 user-data 里加 ``early-commands`` 跑 ``wipefs -a``。

安全边界是测试重点：默认只自动擦"唯一一块本机盘"，多盘不擦；
跳过可移动设备与已挂载设备；只擦签名不 dd。
"""

import sys
from pathlib import Path

import pytest
import yaml

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from xibmc import storage, unattended                      # noqa: E402


def _autoinstall(**extra) -> dict:
    r = unattended.generate_unattended_config(
        os_id="ubuntu-24.04", hostname="h", admin_password="Pw!",
        network={"dhcp": True}, partition={"method": "automatic"},
        timezone="Asia/Shanghai", persist=False,
        extra_params=extra or None)
    return yaml.safe_load(r["config_content"])["autoinstall"]


def _script(ai: dict) -> str:
    """擦盘那段脚本：现在是多段 early-commands，擦盘固定是第一段。"""
    cmds = ai.get("early-commands") or []
    assert cmds, "early-commands 不该为空"
    assert "wipefs" in cmds[0], "第一段必须是擦盘脚本"
    return cmds[0]


def _wipe_only(**extra):
    """关掉自动确认兜底，只留擦盘段——用于断言"不出 early-commands"的用例。"""
    extra["auto_confirm"] = "off"
    return _autoinstall(**extra)


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(storage, "DB_PATH", db)
    storage.init_db()
    return db


# ------------------------- 默认（auto） -------------------------

def test_default_wipes_single_local_disk(temp_db):
    ai = _autoinstall()
    script = _script(ai)
    # 只认本机块设备，且必须是"唯一一块"
    assert "/sys/block/*" in script
    assert 'count=$(echo $local_disks | wc -w)' in script
    assert '[ "$count" != "1" ]' in script
    # 只擦签名，不 dd 整盘
    assert 'wipefs -a "$dev"' in script
    assert "dd if=/dev/zero" not in script


def test_default_skips_removable_and_mounted(temp_db):
    script = _script(_autoinstall())
    # U 盘 / 已挂载的盘不碰（live 根在 NFS 上）
    assert 'removable' in script
    assert "/proc/mounts" in script
    # 非物理设备一律跳过
    for name in ("loop*", "sr*", "ram*", "dm-*", "md*", "zram*"):
        assert name in script, name


def test_other_sections_unaffected(temp_db):
    ai = _autoinstall()
    assert ai["source"]["id"] == "ubuntu-server-minimal"
    assert ai["storage"]["layout"]["name"] == "lvm"
    # 禁自动更新 / 清 /cdrom fstab / live 环境 mask cdrom.mount /
    # live 环境 mask snapd.seeded / 关机看门狗 = 5 条；再加最后的 install.log
    assert len(ai["late-commands"]) == 6
    assert any("snapd.seeded" in c for c in ai["late-commands"])


# ------------------------- 显式设备列表 -------------------------

def test_explicit_device_list(temp_db):
    ai = _autoinstall(wipe_disks=["/dev/sda", "/dev/nvme0n1"])
    assert 'targets="/dev/sda /dev/nvme0n1"' in _script(ai)


def test_device_list_as_string(temp_db):
    ai = _autoinstall(wipe_disks="/dev/vda; /dev/vdb")
    assert 'targets="/dev/vda /dev/vdb"' in _script(ai)


def test_device_list_still_skips_mounted(temp_db):
    """显式列了设备也照样做挂载检查——防误伤。"""
    script = _script(_autoinstall(wipe_disks=["/dev/sda"]))
    assert "/proc/mounts" in script
    assert 'wipefs -a "$dev"' in script


# ------------------------- 关闭 -------------------------

@pytest.mark.parametrize("value", ["off", "none", "false", "no", "0",
                                   False, "OFF", " None "])
def test_disabled_variants(temp_db, value):
    ai = _wipe_only(wipe_disks=value)
    assert "early-commands" not in ai


@pytest.mark.parametrize("value", ["auto", "", "on", "true", "yes", "1", True])
def test_enabled_variants(temp_db, value):
    ai = _autoinstall(wipe_disks=value)
    assert "early-commands" in ai


def test_empty_list_falls_back_to_noop(temp_db):
    """给了空列表等于没给，不出 early-commands（不出空 targets）。"""
    ai = _wipe_only(wipe_disks=[])
    assert "early-commands" not in ai


# ------------------------- subiquity 确认框自动答 yes -------------------------
#
# 内核行缺裸 autoinstall 时，subiquity 装机前会问 "Continue with autoinstall?
# (yes|no)"，客户端用 input() 从控制台 tty 读答案。这里钉住自动兜底段。

def _confirm_script(ai: dict) -> str:
    cmds = ai.get("early-commands") or []
    assert len(cmds) >= 2, "自动确认兜底段不存在"
    return cmds[1]


def test_auto_confirm_on_by_default(temp_db):
    ai = _autoinstall()
    script = _confirm_script(ai)
    # 只在该出现的提示真的在屏幕上时才写 yes
    assert "Continue with autoinstall" in script
    assert "/dev/vcs" in script
    assert "printf 'yes\\n'" in script
    assert "/dev/tty1" in script


@pytest.mark.parametrize("value", ["off", "none", "false", "no", "0", False])
def test_auto_confirm_disabled(temp_db, value):
    ai = _autoinstall(auto_confirm=value)
    cmds = ai.get("early-commands") or []
    assert len(cmds) == 1 and "wipefs" in cmds[0]


def test_auto_confirm_can_stand_alone(temp_db):
    """擦盘关掉、自动确认开着时，early-commands 仍要有那段兜底。"""
    ai = _autoinstall(wipe_disks="off")
    cmds = ai.get("early-commands") or []
    assert len(cmds) == 1
    assert "Continue with autoinstall" in cmds[0]
    assert "wipefs" not in cmds[0]


def test_both_off_means_no_early_commands(temp_db):
    ai = _autoinstall(wipe_disks="off", auto_confirm="off")
    assert "early-commands" not in ai


def test_auto_confirm_handles_serial_console(temp_db):
    """串口控制台没有 vcs，按内核行里的 console=ttyS0 喂。"""
    script = _confirm_script(_autoinstall())
    assert "console=ttyS0" in script
    assert "/dev/ttyS0" in script


# ---------------- 生成的脚本必须是**合法 shell** ----------------
#
# 为什么单独立这一节：early-commands 的脚本是写在 f-string 里的，而 f-string
# 又用三引号定界。结尾写成 ``$wiped"""`` 时，前两个引号会被当成字符串终止符
# 吞掉——生成的脚本最后一行变成 ``echo "...$wiped``（缺收尾引号），
# **整段 shell 语法错误**。2026-11-10 现场就是这样：两段 early-commands
# 全部报错，擦盘没执行，上一次被打断的装机残留的分区表 / LVM / RAID 元数据
# 还在盘上，subiquity 探测块设备直接失败，装机在分区阶段终止
# （报 ``add_info``、"An error occurred. Press enter to start a shell"）。
#
# 上面那些用例只断言"脚本里含某个字符串"，字符串在、引号烂掉照样能过，
# 所以这个 bug 溜了过去。必须真正校验语法。


def _code_lines(script: str) -> list[str]:
    """去掉注释行与空行，只留真正参与语法解析的代码行。

    注释里常带中文引号（如 ``只在"唯一一块本机盘"时擦``），直接数全文引号
    会被注释里的配对干扰，判不出代码行缺引号。
    """
    out = []
    for line in script.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        out.append(line)
    return out


@pytest.mark.parametrize("extra", [
    {},                                                  # 默认：擦盘 + 自动确认
    {"wipe_disks": "auto", "auto_confirm": "on"},
    {"wipe_disks": ["/dev/sda", "/dev/nvme0n1"], "auto_confirm": "on"},
    {"wipe_disks": "auto", "auto_confirm": "off"},       # 只擦盘
    {"wipe_disks": "off", "auto_confirm": "on"},         # 只自动确认
])
def test_early_commands_scripts_have_balanced_quotes(temp_db, extra):
    """每段脚本的非注释行里，双引号必须成对。

    奇数个 = 必有未闭合，就是那个吞引号的 bug。纯 Python 判定，不依赖平台。
    """
    ai = _autoinstall(**extra)
    cmds = ai.get("early-commands") or []
    assert cmds, "early-commands 不该为空"
    for idx, script in enumerate(cmds, 1):
        n = sum(line.count('"') for line in _code_lines(script))
        assert n % 2 == 0, (
            f"第 {idx} 段 early-commands 的双引号数量为奇数（{n}），"
            f"必有未闭合引号；末行 = {script.strip().splitlines()[-1]!r}"
        )


@pytest.mark.parametrize("extra", [
    {},
    {"wipe_disks": "auto", "auto_confirm": "on"},
    {"wipe_disks": ["/dev/sda"], "auto_confirm": "on"},
    {"wipe_disks": "auto", "auto_confirm": "off"},
    {"wipe_disks": "off", "auto_confirm": "on"},
])
def test_early_commands_scripts_are_valid_shell(temp_db, extra, tmp_path):
    """每段脚本都要通过 ``sh -n``（只解析语法、**不执行**）。

    这是比数引号更强的判据：能抓住引号、heredoc、case/esac、括号等一切
    会让 shell 拒绝解析的写法。用 ``-n`` 而不是真跑，确保不会碰到
    wipefs / printf 到控制台这类有副作用的命令。

    环境没有 sh（纯 Windows 无 MSYS/Git-bash）时跳过，不算失败。
    """
    import shutil
    import subprocess

    sh = shutil.which("sh") or shutil.which("bash")
    if not sh:
        pytest.skip("环境没有 sh/bash，跳过 shell 语法校验")
    if "system32" in sh.lower() and sh.lower().endswith("bash.exe"):
        pytest.skip("WSL bash 无法直接校验 Windows 路径，跳过")

    ai = _autoinstall(**extra)
    cmds = ai.get("early-commands") or []
    assert cmds, "early-commands 不该为空"
    for idx, script in enumerate(cmds, 1):
        f = tmp_path / f"early_{idx}.sh"
        f.write_text(script, encoding="utf-8")
        r = subprocess.run(
            [sh, "-n", str(f)], capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )
        assert r.returncode == 0, (
            f"第 {idx} 段 early-commands 不是合法 shell（{sh} -n 退出码 "
            f"{r.returncode}）：{(r.stderr or r.stdout).strip()}\n"
            f"末行 = {script.strip().splitlines()[-1]!r}"
        )


def test_wipe_script_echoes_result_with_closing_quote(temp_db):
    """擦盘脚本的结果行必须带收尾引号（直接钉住这次的回归点）。"""
    script = _script(_autoinstall())
    result_lines = [l.strip() for l in script.splitlines()
                    if "已擦除签名的盘" in l]
    assert result_lines, "擦盘脚本缺少结果输出行"
    line = result_lines[0]
    assert line.endswith('"'), f"结果行缺收尾双引号：{line!r}"
    assert line.count('"') == 2, f"结果行引号不成对：{line!r}"
