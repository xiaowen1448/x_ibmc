# x_ibmc PXE 重构进度交接（截至 2026-11-07，P0→P4 + 批量装机 Phase A→E + 多厂商 PXE 兼容全部完成）

> 方案原文：`.stepcode/plans/session-01a19b37-f287-7110-8e5f-dbb715d6c281.md`（5 个 Phase 的完整设计）
> 批量装机方案：`.stepcode/plans/session-01a19f05-6777-7846-b8c6-36051d477b0d.md`
> （netboot.xyz + Installer 经验落地，Phase A→E）
> 下次继续时：先读本文件顶部的"待办清单"，按 P0→P4 顺序执行；每个 Phase 完成后更新下方"已完成明细"。

## 总体状态

| 阶段 | 内容 | 状态 |
|------|------|------|
| Phase 1 | ISO 目录化（ISOCatalog + API + 存储表） | ✅ 完成 |
| Phase 2 | 菜单模板引擎 + 前端三栏构建器 | ✅ 完成 |
| Phase 4.1 | serve_pxe_file Range/ETag/分级缓存 | ✅ 完成 |
| 附加流 | netboot.xyz 风格目录（endpoints/hierarchy/bootcfg + API + 前端面板） | ✅ 完成 |
| Phase 3 | 客户端注册表（client_registry + API + 前端 + per-client 菜单） | ✅ 完成 |
| Phase 4.2-4.3 | 传输监控 transfer_monitor + 带宽面板 | ✅ 完成 |
| Phase 5 | pxe_local / pxe_server 架构整合（backend.py） | ✅ 完成 |
| 环境 | pytest-asyncio + pytest.ini | ✅ 已修 |
| 装机 A | 机器档案库（pxe_machines + Excel 导入）+ 地基缺陷修复 + 文件上传 | ✅ 完成 |
| 装机 B | 按序列号渲染应答文件（/pxe/ks + install-done 回调） | ✅ 完成 |
| 装机 C | 自动 RAID（带外 Redfish + %pre CLI）与网络配置 | ✅ 完成 |
| 装机 D | 批量编排（provision op）+ netboot.xyz 接线（/pxe/boot.cfg） | ✅ 完成 |
| 装机 E | PXE 页面 Tab 化重构 + 装机工作台前端 | ✅ 完成 |
| 收尾 | 回归测试（26 例）+ 全量验证 + 使用指南 | ✅ 完成 |
| 修复轮 | netbootxyz 模式三个"装机必败"缺陷（变量/label/种子） | ✅ 完成（2026-11-03） |
| 增强轮 | 带外网络 / Windows 五件套 / 按 MAC 引导 / 覆盖面与 CMDB | ✅ 完成（2026-11-03） |
| 现场修复 | Ubuntu live 安装源切回官方完整 ISO（自建 casper 包导不动） | ✅ 完成（2026-11-03） |
| 多厂商兼容 | 联想 / 浪潮 / 超聚变等服务器 PXE 引导兼容（本机引擎 + Go 引擎） | ✅ 完成（2026-11-07） |

> **P0→P4 全部完成（2026-11-03）**：客户端注册表、传输监控、netboot.xyz 目录 UI、
> 后端抽象、测试环境均已落地并验证。
> **批量装机 Phase A→E 全部完成**：机器档案库、地基缺陷修复、按序列号渲染应答文件、自动 RAID（带外 + %pre）与网络配置、批量编排、netboot.xyz 接线、PXE 页面 Tab 化重构。
> **多厂商 PXE 兼容完成（2026-11-07）**：见文末「多厂商服务器 PXE 引导兼容」专章，
> 本机引擎与 Go 引擎已对齐，双引擎均有回归测试。
> 后续 Phase B→E 见 `.stepcode/plans/session-01a19f05-6777-7846-b8c6-36051d477b0d.md`。

---

## netbootxyz 模式缺陷修复轮（2026-11-03）

对比 `D:\netboot.xyz` 与 `D:\Installer` 后发现：**netbootxyz 菜单模式此前根本导不动装机**。
三个缺陷都用硬证据确认（渲染产物 + 数据库扫描），不是推测。

### 缺陷 1（P0，装机必败）：层级菜单从不定义运行期变量

`hierarchy.HierarchicalMenu().render()` 的产物引用 `${live_endpoint}`、
`${<distro>_mirror}`、`${<distro>_base_dir}`，却既没有 `chain boot.cfg`
（上游 `menu.ipxe.j2:11` 是 `chain --autofree boot.cfg ||`），也没有内联它们。

实测：1723 行菜单里 **37 个 `<distro>_mirror/_base_dir` + `live_endpoint` 全部未定义**。
后果是所有发行版安装条目、所有 live 条目、以及 8 个用 `${live_endpoint}` 的
工具盘（bootrepair / caine / redorescue / rescatux / supergrubdisk / uefishell /
zfsbootmenu / memtest86plus）的 kernel URL 都退化成相对路径 → 下载失败。
classic 模式用绝对 URL 所以不受影响，因此这个问题一直很隐蔽。

**修法**：`bootcfg.BootConfig` 抽出 `variable_lines(live_endpoint)`（纯 `set` 行），
`hierarchy.render()` 把它**内联**在菜单头部。选内联而不是 `chain` 的理由：
本项目设计就是"单文件扁平化、避免多文件链载"，内联少一次 HTTP 往返，
也不依赖链载脚本 `exit` 后是否把控制权交回调用方。同时补了上游的
`isset ${arch} && goto skip_arch_detect || cpuid --ext 29 && set arch x86_64 || set arch i386`
架构探测。

### 缺陷 2（P0，死条目）：无 mirror 又无 endpoint 的发行版照样进菜单

上游 `boot.cfg.j2` 只为**同时定义了 `mirror` 与 `base_dir`** 的发行版生成
`set X_mirror`；blackarch / vyos / freebsd / rhel / vmware 等 12 个发行版在
上游是靠各自的 `*.ipxe.j2` 硬编码 endpoint 引导的。我们扁平化后没有那份映射，
却仍然给它们发 `${blackarch_mirror}/...` 的死条目。

**修法**：`hierarchy` 新增 `_netboot_ep_for()` / `_bootable_versions()`，
`_release_menu()` 与 `_category_has_items()` 只收录"有 netboot endpoint 或
有 mirror"的发行版。菜单从 1723 行降到 1522 行，未定义变量归零。

### 缺陷 3（P1）：boot.cfg 不能作为链载目标

`bootcfg.render()` 结尾是 `goto main_menu`，而 boot.cfg 里**没有这个 label**，
iPXE 会直接报 "No such label" 中断。

**修法**：改为上游语义——`:architectures` 块以 `:architectures_end` 收尾、
新增 `:clouds`（`ipxe_cloud_config=gce` → `console=ttyS0,115200n8`）、
最后 `goto end` / `:end` / `exit`。作为链载目标时 `exit` 把控制权交回调用方。

### 缺陷 4（P0-2，数据污染）：种子脚本截断 YAML 折叠标量

`tools_pxe/seed_netbootxyz.py` 逐行解析上游 `defaults/main.yml`，而上游大量使用
**折叠标量**（值在下一行续行）：

```yaml
    kernel: https://boot.dasharo.com{{ endpoints.dts.path }}/bzImage-v{{ endpoints.dts.version
      }}
```

逐行解析把 `}}` 整行丢掉，只剩解析不掉的半个占位符。另外 `name` 字段根本没走
Jinja 解析，全局 `{{ kernel_params }}` 也没处理。

数据库实测 3 个 utility key（× 多个 arch scope）被污染：
`dts`（kernel/initrd 残留 `{{ endpoints.dts.version`）、
`rescatux`（kernel 残留）、`memtest86plus`（name 变成
`Memtest86+ {{ endpoints.memtest86plus.version }}`，直接泄漏到菜单的 echo 行）。

**修法**：新增 `_join_folded()` 合并续行；`_resolve_jinja()` 改为返回
`(文本, 未解析占位符列表)` 并处理 `{{ kernel_params }}`；`name` 也过一遍解析；
`seed_all()` 把未解析项汇总进 `stats["utilities"]["unresolved_jinja"]`
（不再静默产出坏地址）。已重跑 `seed_all()` 修复 `data/xibmc.db`，现有 40 条
utility 全部零残留。

### 改动文件

| 文件 | 改动 |
|----|----|
| `xibmc/pxe_local/bootcfg.py` | 新增 `var_name()`（公开）/ `variable_lines()` / `arch_lines()` / `cloud_lines()`；`render()` 重写为可链载的自洽脚本 |
| `xibmc/pxe_local/hierarchy.py` | `render()` 内联变量行 + 架构探测；`_release_boot_lines` 改用 `var_name`；新增 `_netboot_ep_for` / `_bootable_versions`；修 logger 名 |
| `tools_pxe/seed_netbootxyz.py` | `_join_folded()`；`_resolve_jinja()` 返回残留列表 + 处理 `kernel_params`；`name` 参与解析 |
| `tests/test_netbootxyz_menu.py` | **新增 13 例**（原 26 → 39） |

### 验证

```bash
python -c "from xibmc.api.app import create_app; create_app()"   # OK, 218 路由
python -m pytest tests/ -q                                        # 39 passed
# 实测 /pxe/menu.ipxe（menu_mode=netbootxyz）：200、71042 字节、151 条 kernel 行、
#   未定义变量 0 个、残留 Jinja 0 个
# 实测 /pxe/boot.cfg：200、悬空 goto 0 个、以 exit 收尾、live_endpoint 按客户端 IP 解析
```

**变异检验**（确认测试不是空断言）：分别回退"内联变量行"、"`exit` 收尾"、
"折叠续行合并"三处，对应测试分别挂 5 / 1 / 1 例，还原后全部恢复 13 passed。

---

## 增强轮：把两个参考项目剩下的能力补齐（2026-11-03）

缺陷修完后 netboot.xyz 模式已经能装机。这一轮按用户确认的顺序
（带外网络 > Windows > 按 MAC 差异化 > 覆盖面/CMDB）补齐剩余差距。

### 1. 带外（BMC）网络自动配置 —— 对齐 Installer

上游 Installer 的 ks 模板在 `%pre` 用 `ipmitool lan set 8 ...` 把 BMC 设成静态 IP，
机器上架通电后带外即可达。我们原来只有 `ipmi_ip/mask/gw` 字段却没人生成它。

新增 `xibmc/pxe_local/bmcnet.py`（与 `raid.py` 同构）：

- ``BmcNetworkPlan``：ip/mask/gateway/channel/set_bootdev；``from_machine`` 认
  档案的 ``ipmi_ip``/``ipmi_mask``/``ipmi_gw``（也认 ``bmc_ip`` 等别名）。
  **三项不填 → ``enabled=False``**，现场没规划带外网段就不动 BMC。
- ``render_pre_script()`` 生成 kickstart ``%pre`` 片段；与 RAID 段**合并进同一个
  ``%pre``**（``profiles.render()`` 里拼接），不出现两个 ``%pre``。
- 避开上游的硬伤：
  - LAN channel **自动探测 1~11**（上游写死 8；共享网口通常是 1）；
  - 读 ``IP Address Source`` 字段判断是否 DHCP（上游管道后取 ``$?`` 拿到的是
    grep 的退出码）；
  - **幂等**：已是目标 IP 就跳过（重装/重复执行不该反复改带外）；
  - ``ipmitool chassis bootdev`` **默认关闭**（引导顺序由装机编排管）；
  - 工具获取：PATH → 包管理器（apt-get/yum 按 family 选）→ ``/pxe/soft/`` 下载；
  - 日志函数叫 ``bmclog``/``BMC_LOG``，**不覆盖 RAID 段的 ``log``/``LOG_FILE``**
    （两段合并进同一个 ``%pre`` 时后者会赢，日志就全写进一个文件）。
- 默认开关：``pxe_provision.bmc_network_enabled``（默认 true）、
  ``bmc_set_bootdev``（默认 false）。
- 新 API：``POST /pxe-local/bmc-network/validate``、``POST /pxe-local/bmc-network/preview``
  （可传 ``serial`` 按档案渲染）。
- 前端：「装机方案」表单加「装机时把带外(BMC)设为静态 IP」复选框与
  「预览带外脚本」按钮（``web/index.html`` + ``web/js/pxe-provision.js``）。

### 2. Windows 安装条目补全 —— wimboot 五件套 + arch/url 交互

原来 ``hierarchy._windows_menu`` 只发单个 ``boot.wim``，导不动 Windows 安装。

对齐 ``windows.ipxe.j2``：

- ``initrd -n`` 五件套：``bootmgr`` / ``bootmgr.efi`` / ``bcd`` / ``boot.sdi`` /
  ``boot.wim``，**逐行照抄上游**（含 ``boot/bcd`` 与 ``Boot/BCD``、
  ``boot/boot.sdi`` 与 ``Boot/boot.sdi`` 的大小写回退链）——那是无数生产环境
  验证过的形式，自己"简化"过反而导不动。
- ``win_arch``（x64/x86）与 ``win_base_url`` 交互菜单；``win_arch`` 设在**脚本头部**
  而不是 Windows 分类体内，否则 ``:win_arch_set`` 的 ``goto cat_windows`` 会把它
  重置回 x64。
- ``win_base_url`` **默认指向本服务的 ``/pxe/images/windows``**（比上游"必须手输
  URL"零配置），``:win_url_set`` 仍可改成任意已解压 ISO 根。
- 配套：``bootcfg`` 给 ``${memdisk}`` / ``${wimboot}`` 补了**可用默认值**
  （``${live_endpoint}`` 推导 + 指向 ``/pxe/soft/``），否则 Windows 条目与
  memdisk 工具盘默认就导不动。
- 配套：上传放开到**安全相对子路径**（``x64/bootmgr``、``x64/boot/bcd``），
  否则 wimboot 的目录结构没法经界面上传；落盘后仍有一次包含性校验。

### 3. 按 MAC 差异化引导 —— netboot.xyz README 的设想落地

- ``dhcp.DHCPService`` 新增 ``mac_boot_resolver`` 钩子，
  ``_resolve_boot()`` 优先级 **按 MAC 覆盖 > 按 arch 默认**；解析异常只记 warning
  并回落默认链路，不让机器卡在 DHCP 上。
- ``service.LocalPXEManager._mac_boot_resolver()``：
  - iPXE 客户端：注册表绑了 ISO/模板，或档案按 ``mg_nic_mac`` 登记过且指定了
    os_id → 下发带 ``?mac=`` 的菜单脚本。**DHCP 阶段只有 MAC、还没有 IP**，
    按 IP 反查注册表在第一轮引导时必然落空，所以这一条是"第一次引导就装对系统"的关键；
  - 经典 UEFI 客户端：档案登记过 + TFTP 有 ``grub.cfg`` → 直接拿 ``grub.cfg``
    作 bootfile。
- ``serve_pxe_menu`` 认 ``?mac=``（getattr 兜底，测试桩请求没有 ``query_params``）。
- ``client_registry.ClientRegistry.by_mac()``（原来只有 ``by_ip``）。
- 新增 `xibmc/pxe_local/grubcfg.py`：从 ISO 目录生成经典 UEFI ``grub.cfg``，
  内核行只写 ``inst.repo=`` + ``inst.ks=`` + ``inst.ks.sendmac inst.ks.sendsn``
  （对应 Installer 的 ``grub.cfg.tmpl``）。避开上游两个坑：
  **不用 ``search --set=root`` 找 LABEL**（换盘符就失效）、地址全走 HTTP；
  preseed 的 ``mirror/http/hostname`` + ``mirror/http/directory`` 正确拆分
  （给整条 URL 是无效配置）。
- 新 API：``GET /pxe-local/grub-menu``（预览）、
  ``POST /pxe-local/grub-menu/generate``（写进 TFTP 根并 reload boot files）。

### 4. 覆盖面与 CMDB 增强

- **endpoint 文件名从 ``files`` 清单认**，不再硬编码 ``vmlinuz``/``initrd``/
  ``filesystem.squashfs``。实测：nixos 内核是 ``bzImage``、arch 是
  ``vmlinuz-linux`` + ``initramfs-linux.img``、squashfs 有
  ``airootfs.sfs``/``image.squashfs``/``rootfs.sfs`` 变体。新增
  ``EndpointCatalog.file_names()``；没有 squashfs 的条目（如 debian 的
  live-kernel）**从 live 菜单剔除**，不再发必然 404 的 ``url=``。
- **anaconda 上报的全部网卡落库**（对齐 Installer ``FillNicInfo``）：
  ``_anaconda_nics()`` 解析所有 ``X-Rhn-Provisioning-Mac-N`` 头（上游
  ``strings.Split(ProMac1," ")[1]`` 不判长度，缺头就 panic）；MAC 必须能归成
  6 组十六进制才落库（``normalize_mac`` 对无法解析的文本按原样返回，直接写会把
  脏值写进 CMDB）；新增 ``pxe_machines.nics_json`` 列 + ``init_db()`` 兼容迁移。
- **只读查询端点**（对齐上游 ``api.md``）：``GET /pxe-local/sns``（``GetAllSN``）、
  ``GET /pxe-local/machines/column-names``（``ReturnColumnNames``，附带中文/英文
  表头、是否必填与别名表）。
- 顺手修了两个地基问题：``pxe_machines.hostname`` 是 UNIQUE，两台空 hostname 的
  机器会撞唯一键 → 插入时默认用序列号顶（与 ``device_label`` 同一策略）；
  ``upsert_pxe_machine`` 的 INSERT 分支漏了 ``nics_json`` 列。

### 改动文件

| 文件 | 改动 |
|----|----|
| `xibmc/pxe_local/bmcnet.py` | **新增**：带外网络方案 + `%pre` 片段生成 |
| `xibmc/pxe_local/grubcfg.py` | **新增**：经典 UEFI grub.cfg 生成 + 写 TFTP |
| `xibmc/pxe_local/hierarchy.py` | Windows 五件套 + arch/url 交互；live 菜单按 squashfs 过滤 |
| `xibmc/pxe_local/bootcfg.py` | `${memdisk}`/`${wimboot}` 可用默认值 |
| `xibmc/pxe_local/endpoints.py` | `file_names()` 从 files 清单认文件名 |
| `xibmc/pxe_local/client_registry.py` | 新增 `by_mac()` |
| `xibmc/pxe_local/machines.py` | `note_ks_request(nics=...)`、`_clean_nics`/`_load_nics`、`HEADER_ALIASES` |
| `xibmc/pxe_local/service.py` | `_mac_boot_resolver()` + 装配进 DHCPService |
| `xibmc/pxe_local/dhcp.py` | `mac_boot_resolver` 钩子 + `_resolve_boot()` |
| `xibmc/pxe_local/profiles.py` | 带外网络方案并入 `%pre`；`bmc_network_enabled` 默认值 |
| `xibmc/storage.py` | `pxe_machines.nics_json` 列 + 迁移；hostname 默认值 |
| `xibmc/api/routes/local_pxe.py` | `?mac=` 寻址、`_anaconda_nics()`、grub-menu 两条端点 |
| `xibmc/api/routes/pxe_provision.py` | bmc-network 两条、sns、column-names；上传放开子路径 |
| `web/index.html` / `web/js/pxe-provision.js` | 带外网络开关 + 预览按钮 |
| `tests/test_bmc_network.py` | **新增 26 例** |
| `tests/test_mac_based_boot.py` | **新增 23 例** |
| `tests/test_coverage_cmdb.py` | **新增 15 例** |
| `tests/test_netbootxyz_menu.py` | 补 Windows / endpoint 文件名 **+8 例** |

### 验证

```bash
python -c "from xibmc.api.app import create_app; create_app()"   # OK, 224 路由
python -m pytest tests/ -q                                        # 139 passed（原 26）
# 实测 /pxe/menu.ipxe（menu_mode=netbootxyz）：200、70501 字节、149 条 kernel 行、
#   未定义变量 0、悬空 goto 0、残留 Jinja 0
# 实测新端点：/pxe-local/sns、/machines/column-names、/grub-menu、
#   /bmc-network/preview（未知序列号按预期 404）、/raid/preview 全部 200
# data/xibmc.db 已自动补上 pxe_machines.nics_json 列
# 生成的 %pre 三段变体（带 soft+网关 / 无 soft+无网关 / set_bootdev）bash -n 全过
```

**遗留（有意保留）**：`/api/pxe-server/*`（远程 SSH 后端）仍直接调用 `pxe_server`
模块函数，形状与本地不同，本次未强改。

### 装机 Phase E — PXE 页面 Tab 化重构 + 装机工作台 ✅ 已完成（2026-11-03）

- `web/index.html`：本机模式（`#pxe-mode-local`）由 10 个平铺面板改为 **5 个 Tab**
  （`#lp-tabs` + `[data-lp-tab-panel]`）：
  | Tab | 内容 |
  |----|----|
  | 装机工作台（默认） | ① 机器档案 ② 装机方案 ③ 一键开刷与看板 ④ 渲染结果预览 |
  | PXE 服务 | 本机 PXE 服务 / 服务配置 / 引导文件（固件） |
  | 安装源 | 镜像分发配置 / 安装源目录（netboot.xyz） |
  | 启动菜单 | iPXE 启动菜单 / 菜单模板构建器 |
  | 客户端与监控 | 客户端识别与绑定 / 文件分发目录 / TFTP 传输记录 / 服务日志 |
  **只包了一层 div，所有既有面板的 id / class / 文案原样保留**，因此
  `pxe-local.js` / `pxe-clients.js` / `pxe-menu-builder.js` 的绑定逻辑零改动。
- `web/js/pxe-provision.js`（新，IIFE 风格与 pxe-clients.js 一致）：
  档案表格（状态过滤 / 勾选 / 编辑 / 绑 BMC / 预览 / 删除）、Excel+CSV 导入（坏行逐条提示）、
  模板与档案下载、方案表单（OS / RAID 级别 / 成员盘 / 热备 / 工具 / 写缓存 / root 密码 / 时区 / DNS / 分区 / 超时）、
  「套用到选中机器」批量模板、应答文件与 RAID %pre 预览、一键开刷（未绑 BMC 的机器先拦下来）、
  状态看板（按状态分组 + 阶段 + 错误 + 应答请求次数）与任务表、有机器在装机中时自动 5s 轮询。
- `web/js/pxe-local.js`：新增 `lpShowTab/lpBindTabs/lpApplyTabFromHash`（切可见性 + hash 记忆
  `#lp-tab=<name>`），并在 `loadLpPage()` 里初始化。
- `web/style.css`：补 `#lp-tabs`、`.lp-tab-panel`、`#lp-machines-table` 换行规则，并补上
  一直缺失的 `.badge` / `.badge.ok` / `.badge.warn` / `button.link` / `.inline-check`。

**验收**：页面 200、`pxe-provision.js` 200、5 个 Tab 面板与 5 个 chip 均在 HTML 中；
`/api/pxe-local/provision/status` 与 `/api/pxe-local/machines/template.xlsx` 实测 200；
用 node + DOM 桩跑通工作台核心逻辑（档案渲染 2 行 / 计数 / 看板 / 任务表 /
RAID 预览面板 / 默认值保存且密码不明文回显）；
`python -m pytest tests/ -q` → **24 passed**；既有面板 id 全部保留。

## 批量装机使用指南（Phase A→E 落地后的完整流程）

1. **启动服务**：`scripts\start.bat`（默认 `0.0.0.0:8787`，监听所有网卡）。
2. **打开「PXE → 装机工作台」**（默认 Tab）。
3. **登记机器**：① 区点「下载模板」拿到 Excel → 现场填「设备标签/序列号/hostname/带外 IP/业务 IP」
   →「导入 Excel / CSV」。序列号是 anaconda 寻址的唯一键，**必须与 DMI 里的 product_serial 一致**
   （Linux 下 `dmidecode -s system-serial-number`，Windows 下 `wmic bios get serialnumber`）。
4. **关联 BMC**：档案行「绑 BMC」→ 选资产（用于带外建 RAID 与设引导顺序）。
5. **填方案**：② 区选 OS、RAID 级别与成员盘（`0:0,0:1,0:2` 形式）、热备、RAID 工具、写缓存、
   root 密码、时区、DNS → 勾选多台 →「套用到选中机器」。
6. **（可选）预览**：「预览应答文件」看这台机器会拿到的 kickstart/autoinstall；
   「预览 RAID 脚本」看 `%pre` 会执行什么。
7. **开刷**：③ 区勾选机器 →「开始装机」。每台机器依次：带外建 RAID → PXE 一次引导 →
   重启 → 等 `%post` 回调 → 恢复硬盘启动。看板实时显示阶段与错误。
8. **放 RAID CLI 工具包**（若要走 `%pre` 兜底或机器无 Redfish Volumes）：
   「安装源」Tab 的文件上传，角色选 `soft`，上传 `storcli64` / `perccli64` / `arcconf` /
   `megacli` / `hpssacli`；`%pre` 会从 `http://<本机>:8787/pxe/soft/<文件名>` 自动下载。
9. **排查**：「客户端与监控」Tab 看 DHCP 观测、TFTP/HTTP 传输与带宽、服务日志；
   档案的「引导次数」> 0 说明 anaconda 来要过应答文件。

**装机链路**：网卡 PXE → DHCP/ProxyDHCP 下发 `BOOTX64.EFI` → TFTP 取固件 →
HTTP 取 `/pxe/menu.ipxe`（per-client 绑 ISO 且档案登记过 → 直启装机条目，
kernel 行带 `inst.repo=` + `inst.ks=<base>/pxe/ks?mac=<mac>` + `inst.ks.sendmac inst.ks.sendsn`）
→ anaconda 带序列号来要 `/pxe/ks` → 渲染该机器的应答文件（hostname/静态 IP/`$6$` 密码/
`%pre` RAID/`%post` 回调）→ 装机 → `%post` 回调 `POST /pxe/install-done` → 档案置 installed。

**菜单模式**：`pxe_local.menu_mode` = `classic`（默认，ISO 目录驱动的模板菜单）|
`netbootxyz`（上游 endpoints/releases/utilities 驱动的层级菜单，装机项同样带 sendmac/sendsn）。
可在「启动菜单」Tab 的「读取菜单」里核对两种模式的产物；`/pxe/boot.cfg` 提供
`${live_endpoint}` 与各发行版 mirror 变量。


### 镜像分发配置重做 ✅ 已完成（2026-11-03）

参照 `D:
etboot.xyz` 与 `D:\Installer` 的分发模型，覆盖原「镜像分发配置」面板
（原来是两个下拉框 + "添加到启动菜单"，信息量极少且默认镜像只存 localStorage 下标）。

**上游借鉴**
- netboot.xyz `endpoints.yml`：分发单位 = endpoint，带 `os/version/flavor/arch` 元数据，
  菜单用 `${live_endpoint}${path}` **运行时**拼地址（换网络不用改菜单）；
- Installer：ISO 解压成树经 HTTP 提供，内核行只写 inst.repo 与 ks 两个地址。

**后端**（`local_pxe.py`）
- 新增 `_iso_dist(rec)`：按引导策略算出每个分发源的**三件套**——
  `kernel` / `initrd` 地址、`repo` 安装源地址（http-dir → `/pxe/images/<dir>`、
  cifs → `//<服务器IP>/ubuntu-server`、wimboot → `boot.wim`、full-iso → `/media/iso/<file>`），
  并做**磁盘就绪检查**（`files_ready` / `missing_files`）——`status=ready` 只代表登记成功。
- `GET /pxe-local/isos` 返回 `dist` 与 `is_default`；`default_iso_id` 进 `pxe_local` 配置
  （`GET/PUT /pxe-local/config`），取代原来只存浏览器 localStorage 下标的做法（列表一变就错位）。

**前端**（`web/index.html` + `web/js/pxe-local.js`）
- 面板换成表格 `#lp-dist-table`：镜像 / OS 版本 / 引导策略徽标 / 状态（就绪·缺文件·失败·待导入）/
  kernel+initrd 地址 / 安装源地址 / 体积 / 默认 / 操作；
- 行内操作：复制地址（剪贴板，无权限时退化成输入框）、导入或重新提取、设为默认、删除（含清理）；
- 工具条：刷新 / 扫描 ISO 目录 / 导入全部待处理 / **上传 ISO**（直连 `/api/media/iso/upload`，不用再换页面）；
- 汇总行：总数、登记 ready、磁盘就绪、ISO 合计体积、当前默认分发；
- 底部保留"已提取镜像"概览。

**验收**：`python -m pytest tests/ -q` → **26 passed**（含新增
`test_iso_dist_bundle`：四种策略的 repo/就绪判定 + 默认镜像读写）；
node + DOM 桩跑通表格渲染（4 行、徽标、缺文件、星标、media_base_url 前缀、转义）与全部行内/工具条操作；
线上 `/api/pxe-local/isos` 对真实 11 个分发源返回正确的 `dist` 与 `files_ready`。

## 已知问题 / 遗留事项

1. **历史冒烟脚本无断言**：`tests/test_inspur_vm.py`、`tests/test_three_stage.py` 只有 print + try/except，
   服务不在线也会"通过"；真正的功能校验看 `tests/test_pxe_local_phase3.py`。
2. **`/api/pxe-server/*` 未走 backend 抽象**：远程编排的部署步骤、UEFI 引导文件、无人值守文件等
   仍由 `api/routes/system.py` 直接调用 `pxe_server` 模块函数（形状与本地不同，本次未强改）。
3. **远程后端需显式开启**：`PUT /api/pxe-local/config {"backend": "remote"}` 后才走 SSH 路径，
   且需先在「PXE 服务端设置」里配好 host/账号；未配置时菜单类接口返回 502 可读错误。
4. **当前服务可正常启动**：`python -c "from xibmc.api.app import create_app; create_app()"` 通过，
   API 路由 204 条（pxe-local 56 + machines 12 + files 1 + 装机方案 9），客户端文件路由含
   `/pxe/ks`、`/pxe/user-data`、`/pxe/preseed.cfg`、`POST /pxe/install-done`、`/pxe/boot.cfg`。
5. `web/js/pxe-menu-builder.js` 使用的 `badge` CSS 类在 `web/style.css` 中未定义（既有小瑕疵，不影响功能）。
6. **已修（2026-11-03）**：「检测到上次保存的自定义菜单，是否恢复？」弹窗原来每次进 PXE 页面都弹——
   因为浏览器 localStorage 里留着自定义菜单副本、而后端 `pxe_local.menu_custom` 已被清空。
   现在改为：**每个浏览器会话最多提示一次**（`sessionStorage` 记录），
   「确认」直接写回后端并生效（不再只填编辑器让人再点一次保存），
   「取消」清掉这份过期副本、以后不再提示；`lpMenuReset` 也改用同一个清理函数。
6. **装机 Phase B/C/D/E 未开始**：详见批量装机方案
   `.stepcode/plans/session-01a19f05-6777-7846-b8c6-36051d477b0d.md`。

## 待办清单（按优先级）

### P0 — Phase 3 客户端注册表 ✅ 已完成（2026-11-03）

1. `xibmc/pxe_local/client_registry.py`：`ClientRegistry`（observe/set_group/assign_iso/assign_template/list_clients/by_ip/bulk_assign/mark_installed/delete），进程级共享实例 `registry()`；存储层复用 `xibmc/storage.py` 的 `pxe_clients` CRUD。
2. `xibmc/pxe_local/dhcp.py:289 note_client` 已调用 `registry().observe(...)`，客户端首次 PXE 请求即自动注册（boot_count / last_boot_at / arch 同步更新，30s 观测节流）。
3. `xibmc/api/routes/local_pxe.py` 新增 6 条端点：
   - `GET /api/pxe-local/clients`（group 过滤，附绑定 ISO/模板显示名）
   - `GET /api/pxe-local/clients/groups`
   - `POST /api/pxe-local/clients/bulk-assign`（批量装机入口）
   - `GET/PUT/DELETE /api/pxe-local/clients/{mac}`
4. `serve_pxe_menu`（`local_pxe.py` "客户端文件服务"段）per-client 路由：
   优先级 **自定义脚本 > per-client 绑定 > 默认模板 > 内置生成器**；`assigned_template_id` → 渲染该模板，`assigned_iso_id` → 单 ISO 直启（`engine.render_client_iso`），绑定目标被删时记 warning 并回落默认链路。
5. `web/js/pxe-clients.js` + `web/index.html`「装机编排（客户端注册表）」子面板：分组过滤、勾选批量分配 ISO/模板、标记已装机、清除绑定、删除、行内改分组/绑定；`lpScanClients` 升级为扫描后同时刷新注册表。

**验收（已用 TestClient + 临时库验证）**：per-client 模板渲染命中（`PER-CLIENT-TPL` 出现在菜单中）、未绑定/未知 IP 回落默认菜单、API 全流程（建/查/改分组/非法状态 400/非法 ISO 400/批量分配/删除）通过。

### P1 — Phase 4.2/4.3 传输监控 ✅ 已完成（2026-11-03）

- 新建 `xibmc/pxe_local/transfer_monitor.py`：`TransferMonitor`（begin/finish/record/recent/active_transfers/bandwidth_by_client/total_bandwidth），进程级共享实例 `monitor()`。
- `serve_pxe_file` 回包前 `begin()` 登记，响应发送完成后由 `BackgroundTask` 调 `finish()`，duration 为真实耗时；带宽按 5 秒滑动窗口计算（bytes/window）。
- `GET /api/pxe-local/transfers` 扩展：TFTP 记录 + HTTP 记录合并，新增 `http`（累计请求/流量/失败）、`bandwidth`（总带宽/进行中）、`by_client`（每客户端速率）、`active`（正在下载）。
- 前端"TFTP 传输记录"面板（`web/index.html` + `web/js/pxe-local.js renderLpBandwidth`）：HTTP 总带宽行、进行中下载提示、每客户端带宽表（客户端/窗口流量/速率/请求数/进行中）。

**验收（已用 TestClient + 临时目录验证）**：`GET /pxe/images/vmlinuz` 后 recent 出现记录（client/role/path/size/duration/rate），total_bandwidth 与 by_client 统计正确；`record()` 一次性路径同样入账。

- 新建 `xibmc/pxe_local/transfer_monitor.py`：`TransferMonitor`（record/active_transfers/bandwidth_by_client/total_bandwidth），在 `serve_pxe_file`（`local_pxe.py:687`）回包时记录 bytes_sent/duration/client_ip。
- 现有 `GET /api/pxe-local/transfers`（`local_pxe.py:283`）只读 TFTP 日志，扩展为合并 HTTP 传输统计。
- 前端"TFTP 传输记录"面板（`web/index.html:547`）增加活跃传输/每客户端带宽/总带宽曲线。

### P2 — netboot.xyz 目录前端 UI ✅ 已完成（2026-11-03）

- `web/index.html` 新增「安装源目录（netboot.xyz）」面板（位于菜单构建器与客户端识别之间）：
  三层 chip 切换（镜像目录 / 发行版源 / 工具盘）+ 分层过滤器（OS 文本、仅 live、menu、arch_scope）
  + 汇总行（各层计数 / live 数 / OS Top6）+ 一张按 tab 动态生成表头的表格。
- `web/js/pxe-local.js` 新增 `lpCat*` 系列：`lpCatLoad`（按 tab 取列表并渲染）、
  `lpCatShowKernel`（endpoint 的 kernel/initrd URL，走 `GET /endpoints/{ep_key}` 的两遍自 join）、
  `lpCatShowVersions`（发行版版本清单）、`lpCatDelete`、`lpCatImport`（`POST /catalog/import-netbootxyz`）；
  页面加载时 `lpCatFiltersVisible() + lpCatLoad()`，按钮在 `bindLocalPxeEvents` 统一挂接。
- 按钮 `btn-lp-cat-refresh` / `btn-lp-cat-import` 与三个 tab chip 均已接线。

**验收（已用 node + DOM 桩验证）**：三个 tab 分别渲染 8/7/7 列、行数与接口返回一致，汇总行与
带宽/进行中文本正确；接口侧 `/pxe-local/endpoints|releases|utilities|catalog/summary` 实测有数据
（166 / 38 / 40 条）。

### P3 — Phase 5 架构整合 ✅ 已完成（2026-11-03）

- 新建 `xibmc/pxe_local/backend.py`：
  - `PXEBackend` Protocol（runtime_checkable）：config / status / start / stop / restart / logs /
    menu_get / menu_set / leases / transfers / describe —— 两套实现共同的**运维语义**。
  - `LocalPXEBackend`：薄适配 `LocalPXEManager`，本机专属能力（`tftp` / `lease` / `dhcp` /
    `_log` / `reload_boot_files` / `render_menu*`）经 `__getattr__` 原样透出，旧调用点零改动。
  - `RemotePXEBackend`：把同一组语义翻译成 `pxe_server` 的 SSH 调用（每次操作独立建连/断连），
    并对本地专属成员给出安全空值（`tftp/dhcp/lease → None`、`_log → logging`、
    `render_menu* → 远端菜单`），让 `local_pxe.py` 的端点在远程后端下降级而非 500。
  - 选择器 `select_backend()` / `active_kind()` / `set_backend()` / `available_backends()`，
    读写 settings 键 `pxe_local.backend`（默认 `local`，非法值回退 local）。
- `xibmc/pxe_local/service.py`：`manager()` 改为转发到 `backend.select_backend()`，
  原 `LocalPXEManager` 单例经新增的 `local_manager()` 暴露（本地后端的引擎）。
- `local_pxe.py`：`GET /pxe-local/config` 增补 `backend` 与 `backends` 字段；
  `PUT /pxe-local/config` 支持 `backend` 切换（非法值 400）；菜单读/写/预览三个端点对
  `RuntimeError`（远程不可达）返回 502 可读错误。

**验收**：默认 `local` 下 `manager()` 返回 `LocalPXEBackend` 且 `engine is service.local_manager()`；
`/api/pxe-local/{status,menu,menu(preview),leases,clients,transfers,templates,catalog/summary}`
全部 200；远程后端在未配置 host 时 `status().running=False`、`leases()=[]`、`transfers()=[]`，
`config` 正常返回 SSH 配置；`set_backend('bogus')` → 400。

**遗留（有意保留）**：`/api/pxe-server/*`（`api/routes/system.py`）仍直接调用 `pxe_server`
模块函数，形状与本地不同，本次未强改；远程编排的完整能力（部署步骤、UEFI 引导文件、
无人值守文件）依旧走那套接口。

### P4 — 环境修复 ✅ 已完成（2026-11-03）

- `pip install pytest-asyncio`（1.4.1.post1）已安装。
- 新增 `pytest.ini`：`asyncio_mode = auto`（tests/ 下的历史用例是裸 `async def`，
  无 `@pytest.mark.asyncio` 标记，strict 模式下仍会被判 "async def functions are not
  natively supported"），`testpaths = tests`。
- `python -m pytest tests/ -q` → **10 passed**（原 6 个冒烟用例 + 本次新增 4 个回归用例）。
- 新增 `tests/test_pxe_local_phase3.py`（临时 SQLite 库 + TestClient，不连真实 BMC、
  不起真实 DHCP/TFTP）：
  1. `test_clients_api_full_flow`：clients 列表/分组过滤/PUT 局部更新/非法状态与非法 ISO 400/批量分配/删除/404；
  2. `test_serve_pxe_menu_uses_client_binding`：绑定模板的客户端拿到该模板，未绑定与未知 IP 回落；
  3. `test_transfer_monitor_records_http_download`：`GET /pxe/images/vmlinuz` 后被记录（size/duration/rate），带宽与活跃列表正确；
  4. `test_backend_selector`：默认 local、engine 单例、remote 降级（tftp/lease/dhcp 为 None）、非法后端抛错。

**注意（既有用例的真实覆盖度）**：`tests/test_inspur_vm.py` 与 `tests/test_three_stage.py`
是**无 assert 的冒烟脚本**（打印 + try/except），即使 127.0.0.1:8787 没有服务也会"通过"。
它们转绿只代表 async 收集问题已修复，不代表被测功能被验证——真正的功能校验以上面 4 个回归用例为准。

## 已完成明细（含关键文件）

| 项 | 文件 | 说明 |
|----|------|------|
| 存储三表 | `xibmc/storage.py:78/96/106` + CRUD(:634-830) | pxe_isos / pxe_menu_templates / pxe_clients |
| ISO 目录 | `xibmc/pxe_local/iso_catalog.py` | ISOCatalog：register/import/detect_boot_strategy(:170)/list/delete |
| ISO API | `xibmc/api/routes/local_pxe.py:350-437` | list/scan/import/reimport/import-all/detail/delete |
| 菜单模板引擎 | `xibmc/pxe_local/menu_template.py` | render_data / build_default_template / validate，boot_strategy 查表(:339) |
| 模板 API | `local_pxe.py:561-645` | CRUD + validate + preview + auto-build |
| 菜单服务链路 | `local_pxe.py` serve_pxe_menu | 自定义脚本 > per-client 绑定 > 默认模板 > 内置生成器 |
| Range/缓存 | `local_pxe.py` serve_pxe_file | Accept-Ranges + ETag + kernel 长缓存 / ISO 短缓存 |
| 客户端注册表 | `xibmc/pxe_local/client_registry.py` + `dhcp.py:289` | observe 自动入库 / 分组 / 绑定 / 批量分配 / by_ip 反查 |
| 客户端 API | `local_pxe.py` 客户端注册表段 | clients CRUD + groups + bulk-assign（6 条） |
| 客户端前端 | `web/js/pxe-clients.js` + `web/index.html` 装机编排面板 | 勾选批量分配 ISO/模板、分组、装机状态 |
| 前端构建器 | `web/js/pxe-menu-builder.js` + `web/index.html:466-496` | 三栏：ISO 目录 / 菜单条目 / iPXE 预览 |
| netboot 目录后端 | `endpoints.py` / `hierarchy.py` / `bootcfg.py` / `tools_pxe/seed_netbootxyz.py` | EndpointCatalog + 引导配置组装 |
| netboot 目录前端 | `web/index.html` 安装源目录面板 + `web/js/pxe-local.js` lpCat* | 三层 chip 切换 / 过滤 / kernel URL / 导入 |
| 传输监控 | `xibmc/pxe_local/transfer_monitor.py` + `serve_pxe_file` BackgroundTask | HTTP 分发活跃传输 + 5s 窗口带宽 |
| 后端抽象 | `xibmc/pxe_local/backend.py` + `service.manager()` 选择器 | Protocol + 本地/远程适配 + settings 切换 |
| 机器档案 | `xibmc/storage.py` pxe_machines 表 + `pxe_local/machines.py` | Excel/CSV 导入导出、校验、BMC 绑定、状态机 |
| 档案 API | `api/routes/pxe_provision.py` | machines CRUD/import/template/export/bind-bmc/sync-from-bmc + `POST /pxe-local/files/{role}` |
| 密码哈希 | `xibmc/passhash.py`（新）+ `unattended.py` 改用 | 纯 Python glibc SHA-512 crypt，与 `openssl passwd -6` 一致 |
| PE 脚本 | `xibmc/preos.py` 重写 | Mako 分支改 Python 分支 + f-string，`bash -n` 通过 |
| MAC 归一 | `client_registry.normalize_mac` | 兼容 `-` / `.` 分隔与 Cisco 四点格式 |

## 验证命令备忘

```bash
# 语法/导入
python -c "from xibmc.api.app import create_app; create_app()"
# 单元测试（临时库 + TestClient，不连真实设备）
python -m pytest tests/ -q
# Range 行为
curl -r 0-1023 http://<srv>/pxe/images/ubuntu/vmlinuz   # 期望 206
# per-client 菜单（把 IP 换成已绑定客户端的地址）
curl http://<srv>/pxe/menu.ipxe -H "X-Forwarded-For: 10.0.0.3"
```

---

## 现场修复：Ubuntu live 安装源切回官方完整 ISO（2026-11-03）

### 现象（现场实录）

```
ubuntu-server-casper 62% ... done.
Begin: Trying netboot from 192.168.142.2: .
Begin: Trying to dounload and mount
  http://192.168.142.1:8787/media/iso/ubuntu-server-casper.iso ...
Connecting to ... 124M 0:00:00 ETA
[   13.711335] loop0: detected capacity change from 0 to 408488
BusyBox v1.36.1 (Ubuntu 1:1.36.1-6ubuntu3) built-in shell (ash)
(initramfs) ubuntu-server-casper 100% ... ubuntu-server-casper.iso' saved 199M done.
Unable to find a live file system on the network
```

**下载是好的**——`loop0` 容量从 0 变 408488 块（≈199.5MB）说明整块完整到位。
坏在 ISO 本身的结构，casper 的 `find_livefs` 认不出来。

### 根因（拆包比对）

用 `pycdlib` 把两个 ISO 的目录树列出来对比：

| | 自建 `ubuntu-server-casper.iso` | 官方 `ubuntu-24.04-live-server-amd64.iso` |
|---|---|---|
| 卷标 | `casper` | `Ubuntu-Server 24.04 LTS amd64` |
| disk 目录 | `/_DISK/INFO`（**下划线**） | `/.DISK/INFO` + `CD_TYPE` + `BASE_INSTALLABLE` + `CASPER_UUID_GENERIC` |
| manifest | 无 | `CASPER/FILESYSTEM.MANIFEST` + `FILESYSTEM.SIZE` |
| 其它 | 只有 `CASPER` + `_DISK` | `BOOT`/`EFI`/`POOL`/`DISTS`/`INSTALL` 齐全 |
| CASPER 内容 | `VMLINUZ`/`INITRD`/`FILESYSTEM.SQUASHFS` | `VMLINUZ`/`INITRD` + 分层 `UBUNTU_SERVER_MINIMAL*.SQUASHFS` |

casper 靠 `/.disk` 与卷标判定 live 介质，`_DISK`（下划线）不被识别；
且 24.04 是**分层 squashfs**，casper 要按 `filesystem.manifest` 挂载，
单层 `filesystem.squashfs` 反而对不上。于是报
"Unable to find a live file system on the network" 并掉进 BusyBox。

这正是批量装机方案里标记为"需先验证、否则回退方案 A"的那一条，
现场已经给出答案：**方案 B 不通**。

### 修法：回到 netboot.xyz 的原样做法

`ubuntu.ipxe.j2:143-152` 就是 `url=<官方 live-server-${arch}.iso>`。
官方包结构 100% 规范，`find_livefs` 必识别。代价是客户端要把整块 ISO
下进 tmpfs（~2.5GB，需要足够空闲内存）。

内核行同时对齐上游，补上三个必需参数：

```
kernel <base>/pxe/images/ubuntu/vmlinuz \
    ip=dhcp root=/dev/ram0 ramdisk_size=3500000 cloud-config-url=/dev/null \
    url=<base>/media/iso/ubuntu-24.04-live-server-amd64.iso \
    --- autoinstall ds=nocloud-net;s=<base>/pxe/unattended/
```

`cloud-config-url=/dev/null` **必须带**：否则 subiquity 会去探
`169.254.169.254` 云元数据服务，内网里直接卡住。

### 改动

| 文件 | 改动 |
|----|----|
| `xibmc/pxe_local/menu.py` | `_pick_casper_iso` → `_pick_live_server_iso`：优先官方 live ISO、按版本取最新、**排除一切 `*-casper.iso` 自建包**、按家族关键字过滤；`_version_sort_key` 提升为模块级；ubuntu 分支补 `root=/dev/ram0 ramdisk_size=3500000 cloud-config-url=/dev/null` |
| `xibmc/pxe_local/menu_template.py` | `STRATEGY_CIFS` 分支同样改走官方 live ISO + 上游内核参数 |
| `xibmc/pxe_local/iso_catalog.py` | `ubuntu` / `ubuntu-desktop` 的 boot_strategy `cifs` → `full-iso`（新导入不再建没用的 cifs 树） |
| `xibmc/api/routes/local_pxe.py` | `_iso_dist` 去掉 cifs 的 `//<服务器IP>/...` 分支，遗留 cifs 记录统一按 `/media/iso/<file>` 寻址 |
| `tests/test_ubuntu_live_source.py` | **新增 12 例**：两个 ISO 的真实目录树断言（根因固化）、挑选逻辑 7 例、菜单产物 3 例 |
| `tests/test_pxe_local_phase3.py` | `test_iso_dist_bundle` 的 ubuntu 期望值随策略更新 |

### 验证

```bash
python -m pytest tests/ -q                                        # 151 passed
python -c "from xibmc.api.app import create_app; create_app()"     # OK, 224 路由
# 逐段可达性（TestClient + Range）：
#   /pxe/images/ubuntu/vmlinuz                       -> 206
#   /pxe/images/ubuntu/initrd.img                    -> 206
#   /media/iso/ubuntu-24.04-live-server-amd64.iso    -> 206
# 菜单实际下发（media_base_url=http://192.168.142.1:8787）：
#   kernel .../pxe/images/ubuntu/vmlinuz ip=dhcp root=/dev/ram0 ramdisk_size=3500000
#     cloud-config-url=/dev/null url=.../media/iso/ubuntu-24.04-live-server-amd64.iso
#     --- autoinstall
#   菜单内 ubuntu-server-casper.iso / ubuntu-desktop-casper.iso 出现次数：0 / 0
```

### 下一步（现场要做的）

1. 确认客户端内存足够：`ramdisk_size=3500000` 需要约 3.5GB 空闲内存把
   live-server ISO 展进 tmpfs。物理服务器一般都够；虚机要留意。
2. 重启一台机器实测，预期能看到 casper 挂上官方 ISO、subiquity 起来、
   然后来要 `/pxe/unattended/`（或 `/pxe/ks`）的应答文件。
3. `data/images/ubuntu-server-casper.iso`、`ubuntu-desktop-casper.iso`、
   `ubuntu-server.squashfs`、`ubuntu-desktop.squashfs` 以及
   `data/pxe/cifs/` 现在已经没有代码引用，可以删掉省 ~1.2GB 磁盘；
   `scripts/setup_cifs_shares.bat` 同理。要删我再动手。

## 现场修复：Ubuntu autoinstall 种子地址必须是目录（2026-11-05）

### 现象（现场实录）

菜单模板构建器里给 Ubuntu Server 24.04 配好镜像（默认模板条目
`install-ubuntu-server-24-04`），PXE 引导后**没有自动安装**，落到 subiquity
交互式界面。服务端访问日志（客户端 192.168.142.100）：

```
GET /pxe/menu.ipxe                                  200
GET /pxe/images/ubuntu/vmlinuz                      200
GET /pxe/images/ubuntu/initrd.img                   200
GET /media/iso/ubuntu-24.04-live-server-amd64.iso   200
GET /pxe/unattended/user-data/meta-data             404   <- 重复 11 次
```

内核、initrd、live ISO 全都拉到了，卡在最后一步：autoinstall 的种子没取到。

### 根因

`ds=nocloud-net;s=<url>` 的 `<url>` 必须是**目录**——cloud-init 会在其后拼
`/user-data` 与 `/meta-data` 取种子文件。而菜单生成器拼的是无人值守目录里的
**应答文件名**：

```
s=http://<base>/pxe/unattended/user-data/
```

客户端于是来取 `user-data/meta-data`、`user-data/user-data`，无人值守目录是
扁平文件布局（`user-data` / `ubuntu-24.04-user-data` / `meta-data`），
这两条路径全部 404；NoCloud 判定种子无效，subiquity 退回交互式安装。
`menu_template.py`、`menu.py` 两处生成器都是这个写法。

同一个错误还有两处入口：`grubcfg.py`（经典 UEFI grub.cfg）与
`hierarchy.py`（netbootxyz 层级菜单）把 autoinstall 种子指向单文件端点
`/pxe/user-data`，cloud-init 拼 `/meta-data` 时同样没有路由。

### 修法

1. `local_pxe.serve_pxe_file` 增加 NoCloud 虚拟种子目录映射：无人值守目录下
   `<seed>/user-data` → 文件 `<seed>`，`<seed>/meta-data` → 共享的 `meta-data`。
   扁平文件名从此可以当种子目录用，版本化命名（`ubuntu-24.04-user-data`，
   即「装机方案 → 写入 unattended 目录」的产物）也真正可达。
2. `grubcfg` / `hierarchy` 的 autoinstall 端点改指
   `/pxe/unattended/user-data`（种子目录）。
3. `menu_template._guess_unattended` 改为版本化优先（`<os_key>-<version>-user-data`
   → 家族默认 `user-data`），与 `menu._guess_unattended` 一致；否则模板菜单只会
   引用家族默认文件，按方案渲染出来的应答文件没人用。同时去掉 ubuntu 偏好里的
   `meta-data`——它是 NoCloud 伴生文件，当独立种子会把 meta-data 当 user-data 下发。

### 改动文件

- `xibmc/api/routes/local_pxe.py`：`_nocloud_seed_target()` + `_nocloud_optional_stub()` 扩展
- `xibmc/pxe_local/grubcfg.py`、`xibmc/pxe_local/hierarchy.py`：autoinstall 端点
- `xibmc/pxe_local/menu_template.py`：`_guess_unattended()` 版本化优先
- `tests/test_nocloud_seed_dir.py`：新增 14 条回归用例

### 验证

```bash
python -m pytest tests/ -q                    # 365 passed, 1 skipped
# 菜单实际下发（默认模板）：
#   --- autoinstall ds=nocloud-net;s=<base>/pxe/unattended/ubuntu-24.04-user-data/
# cloud-init 视角取种子：
#   GET /pxe/unattended/ubuntu-24.04-user-data/user-data  -> 200（#cloud-config）
#   GET /pxe/unattended/ubuntu-24.04-user-data/meta-data  -> 200（instance-id）
#   GET /pxe/unattended/user-data/user-data               -> 200（家族默认兜底）
# 越界 / 未知种子目录仍 404，原扁平路径（inst.ks=.../centos.ks）不受影响
```


---

## 多厂商服务器 PXE 引导兼容（2026-11-07）

目标：同一套 PXE 服务能同时引导**联想 ThinkSystem、浪潮 NF、超聚变 xFusion**
以及鲲鹏/飞腾等国产平台，而不是只对某一家的 UEFI 栈可用。
两条引擎（本机自包含 `pxe_local` 与 Go `netboot`）都改，行为对齐。

### 1. 固件类型识别：Option 93 与 vendor class 互为补充

`dhcp.arch_from_option(value, vendor)` 现在按 **Option 93 > Option 60 的
`Arch` 字段 > 兜底 arch** 取值：

- 一部分固件（浪潮/超聚变的部分 UEFI 实现）**省略 Option 93**，只在
  `PXEClient:Arch:00007:UNDI:003001` 里带架构。只认 Option 93 时它们被
  误判成 BIOS，拿到 `undionly.kpxe` 后直接卡死。
- **认不出的 arch 码不再当 BIOS**。0/6/7/9/10/11 之外的取值（PC-98、
  Itanium、RISC-V、龙芯……）没有对应固件，但现代服务器几乎都是 UEFI-only，
  猜 BIOS 必然导不动。改为按 `pxe_local.dhcp_arch_default`（默认 `efi64`）
  兜底，可在配置里改。
- `parse_vendor_class()` 同时给出 `UNDI` 版本号（`003xxx` = UEFI 栈、
  `002xxx` = 传统 BIOS PXE ROM），写进日志便于现场定位。

### 2. PXE 客户端识别：不再只看 vendor class

`dhcp.is_pxe_client(opts, vendor, is_ipxe)` 现在认四种信号：
vendor class 含 `PXEClient`（**大小写不敏感**）、iPXE 标记、Option 93、
Option 94（RFC 4578 客户端标识）。

原因：有些固件的 DISCOVER **不带 Option 60**，proxy 模式下会被当成
"普通 DHCP 客户端"直接忽略——现象就是服务显示已启动、replied 也在涨，
机器却永远停在 DHCP 阶段。手机/电脑这类普通客户端（无 60/93/94）仍然
被判为非 PXE，proxy 与 `pxe_only` 模式继续忽略它们。

### 3. TFTP 文件名兼容：固件硬编码的名字要能映射

`bootfiles.TFTP_NAME_ALIASES` + `tftp._resolve_alias()`：精确命中失败后，
按**基名**查别名表，再按大小写扫一遍根目录。

| 固件请求的名字 | 实际提供 |
|----|----|
| `\EFI\BOOT\BOOTX64.EFI`（UEFI 默认媒体路径，联想旧款/部分浪潮、超聚变） | 该架构已就绪的固件（`ipxe.efi`/`snponly.efi`/…） |
| `BOOTX64.EFI` / `IPXE.EFI` / `grubx64.efi` / `shimx64.efi` | 同上（含大小写兜底） |
| `pxelinux.0` / `pxelinux.com`（传统 BIOS ROM 固定找它） | `undionly.kpxe` |
| `bootaa64.efi` / `grubaa64.efi`（鲲鹏/飞腾） | ARM64 固件 |

安全边界不变：`..` 上跳、盘符、UNC 一律仍然拒绝，**不用别名去掩盖攻击请求**
（`looks_like_traversal()` 单独判定；注意单独的前导斜杠不算穿越——那正是
UEFI 默认路径的写法）。

同时 TFTP OACK 现在应答 `tsize`（RFC 2348/2349）：部分 UEFI PXE 栈拿不到
`tsize` 就认为协商失败直接放弃。`blksize` 行为不变。

### 4. Go 引擎（netboot）同步对齐

| 文件 | 改动 |
|----|----|
| `_netboot_ref/internal/dhcp/dhcp.go` | `archName(opts[93], vendorClass)`：Option 93 → vendor class `Arch` → 兜底 `uefi_x64`；`isPXEClient` 大小写不敏感 + Option 94；Option 43 改为按 `dhcp.option43` 配置 |
| `_netboot_ref/internal/storage/models.go` / `storage.go` | 新增 `dhcp.option43`（off/mtftp/discovery），默认 `off`，带校验 |
| `_netboot_ref/internal/tftp/alias.go` | **新增**：与 Python 同一套固件别名表 + 大小写兜底 + 穿越判定 |
| `_netboot_ref/internal/tftp/tftp.go` | `sendFile` 在精确命中失败时走别名兜底 |
| `xibmc/pxe_local/go_backend.py` | 把 `pxe_local.dhcp_opt43` 同步给 Go；**修掉 `bootfiles.detect()` 不存在导致 `boot_files` 恒为空的缺陷**（Go 侧现在能拿到共享目录里真实的 `ipxe.efi`/`snponly.efi`） |

Option 43 默认值从 `mtftp` 改为 `off` 的依据：本仓库 `dhcp.py` 顶部与
`tests/test_lenovo_pxe_compat.py` 记录的两轮实测都表明，`mtftp` 与
`discovery` 两种写法都会让联想 ThinkSystem 的 UEFI PXE 栈丢弃 OFFER；
dnsmasq 的 proxy-DHCP 本来也不发 Option 43。确实需要的老固件可在
`pxe_local.dhcp_opt43`（或 Go 的 `dhcp.option43`）里显式打开。

改完后已用 `python tools_pxe/build_netboot.py --force` 重建
`_netboot_ref/bin/netboot.exe`。

### 5. 改动文件

| 文件 | 改动 |
|----|----|
| `xibmc/pxe_local/dhcp.py` | `ARCH_CODES`/`DEFAULT_ARCH`/`parse_vendor_class()`/`arch_from_option(value, vendor, default)`/`is_pxe_client()`；`arch_default` 构造参数；`_boot_file_for()` 缺固件时告警并退回 BIOS |
| `xibmc/pxe_local/bootfiles.py` | `TFTP_NAME_ALIASES`/`normalize_tftp_name()`/`alias_candidates()` |
| `xibmc/pxe_local/tftp.py` | `looks_like_traversal()`/`readable_file()`/`_resolve_alias()`/`_build_oack()`；`start()` 记录实际绑定端口 |
| `xibmc/pxe_local/service.py` | 新设置 `pxe_local.dhcp_arch_default`（读写双向校验），传入 DHCPService |
| `xibmc/pxe_local/go_backend.py` | Option 43 同步；修 `boot_files` 下发 |
| `_netboot_ref/**` | 见上表 |
| `tests/test_multi_vendor_pxe_compat.py` | **新增 30 例** |
| `_netboot_ref/internal/dhcp/vendor_compat_test.go` | **新增**：arch 解析 / PXE 识别 / Option 43 配置 |
| `_netboot_ref/internal/tftp/alias_test.go` | **新增**：别名 / 大小写 / 穿越判定 |

### 6. 验证

```bash
python -m pytest tests/ -q                  # 468 passed, 1 skipped（原 438 + 新增 30）
cd _netboot_ref && go test ./...            # 全部 ok
python tools_pxe/build_netboot.py --force   # netboot.exe 重建成功（25.3 MB）
python -c "from xibmc.api.app import create_app; create_app()"   # OK
# TFTP 实传验证（本机回环 + 临时目录）：
#   \EFI\BOOT\BOOTX64.EFI → ipxe.efi（1024 字节，OACK 带 blksize+tsize）
#   BOOTX64.EFI / IPXE.EFI → ipxe.efi；pxelinux.0 → undionly.kpxe
#   menu.ipxe → 文件不存在（无别名，符合预期）；../../etc/passwd → 非法文件名
```

**遗留（有意保留）**：Secure Boot 开启时未签名的 `ipxe.efi` 仍然加载不了，
需要现场放 `shimx64.efi` + `grubx64.efi`（`bootfiles.ARCH_BOOT_FILES` 已把
这两个名字列为 efi64 候选，页面「引导文件（固件）」面板会显示就绪状态）。


---

## 客户端与监控：扫描后只展示在线设备（2026-11-07）

「客户端与监控 → 真实客户端（实时）」原来把**所有**记录堆在一张表里：
DHCP 租约（含早已过期的历史观测）+ 注册表里沉底的旧 MAC。点「扫描网络客户端」
只是把这张表重读一遍，没有真正去扫网络，于是越用越看不清"现在到底有哪几台在网"。

### 改动

- **真正发起扫描**：`扫描网络客户端` 现在调用 `POST /pxe-local/clients/scan`
  （逐地址逐端口 TCP 探测 + 应用层回应校验，见 `_port_serves_app` 的说明），
  用返回的 `alive` 作为"当前在网"快照。
- **扫描后自动过滤历史记录**：新增 `onlineOnly` 视图开关，扫描成功后自动打开。
  表格只保留 `online`（租约未过期）或最近一次扫描打到过的 IP 的设备；
  汇总行给出"已过滤 N 台历史记录"，统计数字仍反映全量，取消勾选即可看回全部。
- **修掉一个让功能完全不可用的缺陷**：vben 请求客户端默认 **10s 超时**
  （`@vben/request` 的 `RequestClient` 构造默认值），而扫 51 个地址实测要 13s+
  ——请求被掐断，按钮看着"什么都没发生"，服务端其实已经跑完并返回 200。
  `scanPxeClientsApi` 现在单独用 180s 超时。
- **原生界面同步**：`lpScanClients()` 同样改为真扫描 + 在线过滤，
  并补上一直没接事件的 `btn-lp-scan-clients`（旧版界面里这个按钮点了没反应）。

### 已知边界

扫描范围是**配置里的 DHCP 地址池**（可在接口里传 `start`/`end` 覆盖）。
ProxyDHCP 模式下地址池不分发地址，若现场的机器都由上游 DHCP 拿地址，
需要把池子配成实际网段，或传 `start`/`end` 扫整个网段（254 个地址约 1 分钟）。

### 验证

```bash
# 浏览器实测（Playwright + chromium）
点「扫描网络客户端」→ POST 200（13.4s）→ 「仅显示在线设备」自动勾选
  → 汇总行：上次扫描 192.168.142.200 - 192.168.142.250 共 51 个地址，在网 0 台
  → 汇总行：已过滤 14 台历史记录
  → 表格 15 行 → 0 行（仅剩空态）
取消勾选 → 15 行历史记录回来；再勾选 → 又只剩在线
```

### 改动文件

| 文件 | 改动 |
|----|----|
| `web-xibmc/src/views/xibmc/pxe/clients/index.vue` | `onlineOnly` / `hiddenOffline` / `visibleClients` / `rowOnline()`；扫描后自动开启过滤；表格与空态改用过滤后的数据 |
| `web-xibmc/src/api/core/pxeLocal.ts` | `scanPxeClientsApi` 超时 180s（默认 10s 会掐断扫描） |
| `web/js/pxe-local.js` | `lpScanClients()` 真扫描 + `lpLoadLeases(onlyOnline)` 在线过滤；补接 `btn-lp-scan-clients` 事件 |
| `web-xibmc/dist/*` | 重新构建 |


---

## Ubuntu 装机 subiquity 崩溃修复（2026-11-07）

现场现象：PXE 引导到 Ubuntu Server，装到一半打出::

    subiquity/ErrorReporter/<pid>.install_fail/add_info:
        An error occurred. Press enter to start a shell
    ... written to /var/crash/<pid>.install_fail.crash

三个独立原因，每一个都足以造成这个崩溃，全部用渲染产物 + YAML 解析验证过：

| # | 原因 | 现场表现 | 修法 |
|---|------|---------|------|
| 1 | netplan 地址写成点分掩码：``192.168.1.5/255.255.255.0`` | subiquity 校验网络配置直接失败 | `_netplan_prefix()` 把掩码转成前缀长度；掩码写错时按 /24 兜底并在文件里留痕 |
| 2 | ``match: {name: "e*"}`` 把静态地址配到**每一块**网卡 | 4 网卡服务器第二块开始地址冲突 | 按引导网卡 **MAC** 匹配；MAC 由档案 `mg_nic_mac` 或「来源 IP → DHCP 观测」反查 |
| 3 | 未登记机器索取 user-data 返回 404 + JSON | cloud-init 解析失败 → subiquity 崩 | 返回合法空 cloud-config（无 autoinstall 段）→ subiquity 正常进入交互式安装，文件注释与服务日志都写明原因 |

另修一个同类隐患：档案是 kickstart 系（CentOS）却按 autoinstall 渲染时，
原来是**静默**把一份 kickstart 当 cloud-config 发下去；现在明确返回 400
并提示改 `os_id`。

### 为什么第 3 条不能返回错误体

Ubuntu 的 ``ds=nocloud-net;s=<url>/`` 是 **cloud-init** 去取
``<url>/user-data``（不是 anaconda，也不带 ``X-Rhn-Provisioning-Mac`` 头）。
拿到 404 + JSON 时 cloud-init 解析失败，subiquity 直接崩；而一份没有
`autoinstall` 段的合法 cloud-config 会让它正常进入交互式界面——
运维能接着手工装完，也不会往 /var/crash 写崩溃文件。

### 改动文件

| 文件 | 改动 |
|----|----|
| `xibmc/unattended.py` | 新增 `_netplan_prefix()` / `_autoinstall_netplan()`；`generate_unattended_config` 增加 `mac` 入参 |
| `xibmc/pxe_local/profiles.py` | `MachineProfile.boot_mac` 字段，render() 下传 |
| `xibmc/api/routes/local_pxe.py` | `_mac_by_client_ip()`；`_UNREGISTERED_USER_DATA`；未登记机器返回空 cloud-config；os_id 格式不匹配时返回 400 |
| `tests/test_subiquity_install_fail.py` | **新增 19 例** |

### 验证

```bash
python -m pytest tests/ -q        # 498 passed, 1 skipped（原 479 + 新增 19）
# 未登记机器：GET /pxe/user-data -> 200，#cloud-config 开头，无 autoinstall 段
# 档案 centos-7.9 + autoinstall -> 400，detail 指明改 os_id
# 登记 ubuntu-24.04 + 静态 IP：
#   addresses: ['192.168.1.55/24']          （原来是 /255.255.255.0）
#   match: {'macaddress': '10:e1:8e:c5:20:ab'}   （原来是 name: e*）
#   storage/updates/apt/identity/late-commands 段齐全，YAML 解析通过
```

### 现场还需要做的事

机器档案里目前只有 `SN-B`（centos-7.9），报错的联想机器（注册表里的
`XCC-7DCN-J9036EP7` 等）**没有登记**，所以它拿到的是空 cloud-config、
会进入交互式安装。要无人值守装机，请在「PXE → 装机工作台 → 机器档案」登记：
序列号（与 DMI `product_serial` 一致）、hostname、业务 IP/掩码/网关、
引导网卡 MAC、`os_id=ubuntu-24.04`。


---

## 客户端扫描提速 + 引导菜单多操作系统无人值守（2026-11-07）

### 一、扫描客户端"请求超时"

两个原因叠加：

1. **前端默认 10s 超时**（``@vben/request`` 的 ``RequestClient`` 构造默认值），
   而扫 51 个地址实测 13s+——请求被掐断，按钮看着"什么都没发生"。
2. **扫描本身慢**：32 线程 + 0.6s 读超时，一个 /24 要一分多钟。

改动：

- ``scanPxeClientsApi`` 单独用 **180s** 超时；
- ``_SCAN_THREADS`` 32→**64**、``_SCAN_READ_TIMEOUT`` 0.6→**0.4**
  （同一地址池实测 13.5s → **4.5s**）；
- 新增**服务端总 deadline**（``_SCAN_MAX_SECONDS = 90``）：到点停手，把已扫到的
  结果带回去并标 ``partial=true``，绝不让请求无限期挂着。

### 二、Windows 无人值守安装（原来是死的）

原菜单对 Windows 只有一条 ``kernel <dir>/boot.wim``——**把 WIM 当内核加载**，
iPXE 根本不认；提取器也只抽了 boot.wim 并拍平在目录根部，wimboot 要的另外
四件 PE 文件压根不在。两条路都导不动。

改动：

- **提取器**（``iso_extractor``）：按 ISO 内的相对路径把整套 PE 引导链落到
  ``<镜像目录>/x64/`` 下——``bootmgr`` / ``bootmgr.efi`` / ``boot/bcd``
  （``Boot/BCD`` 一并落）/ ``boot/boot.sdi`` / ``sources/boot.wim``；
  pycdlib 与 PowerShell 挂载两条路径都补全，并返回 ``pe_ready`` / ``缺失项``。
- **菜单**（``menu._windows_boot_lines``）：改成 wimboot 五件套，
  形态对齐 netboot.xyz 的 ``windows.ipxe.j2``（含 ``boot/bcd`` 与 ``Boot/BCD``
  的大小写回退链），并把 **autounattend.xml 作为 initrd 塞进引导卷**——
  Windows Setup 会在引导卷根目录找它，找到就无人值守装，找不到才弹交互界面。
- wimboot 二进制本身放「文件分发 → soft」角色下（``/pxe/soft/wimboot``），
  页面上传即可；没上传时菜单里会给出显式告警而不是一个看不懂的 404。

### 三、其他主流 Linux / Ubuntu 桌面版

| 系统 | 安装方式 | 菜单参数 | 应答文件差异 |
|----|----|----|----|
| Ubuntu 22.04/24.04 **桌面版** | autoinstall | ``autoinstall ds=nocloud-net;s=…`` | ``source: {id: ubuntu-desktop}`` + apt 镜像显式列出（不给 source 会装 minimal 源再 apt 拉桌面元包，内网直接卡死） |
| Debian 12 **桌面版** | preseed | ``auto=true priority=critical url=…`` | ``tasksel/first = standard, desktop`` |
| Fedora 40/41 Server | kickstart | ``inst.repo=<ISO> inst.ks=…`` | 同 RHEL 系 |
| Fedora 40/41 **工作站版** | kickstart | 同上 | ``@^workstation-product-environment`` |
| openSUSE Leap 15.6 | autoyast | ``install=<ISO> autoyast=…`` | 同 SLES |

catalog 新增 8 个条目（``/api/os-catalog`` 已能下发到前端下拉），
``image_versions.KNOWN_OS_TYPES`` 补 ``fedora-desktop`` / ``sles``。

### 四、顺手修掉的 ISO 指错家族问题

``_guess_iso`` 原来"一个都对不上就退回第一个 ISO"，于是：

- 只有 Windows ISO 的环境里，**Ubuntu 条目会把 Windows 介质当 live 系统传下去**
  （表现为下载成功但找不到 live filesystem）；
- Windows 的关键字里有 ``server``，会命中
  ``ubuntu-24.04-live-server-amd64.iso``；
- Fedora 桌面条目（工作站版叫 Workstation 不叫 Desktop）会指到 Ubuntu 桌面 ISO；
- ``fedora-desktop`` 曾被 ``parse_image_key`` 解析成 ``os_type=fedora`` +
  ``version=desktop``，版本过滤把候选 ISO 全筛光。

现在：已知家族对不上就**返回空**（菜单不挂 ``url=``/``inst.repo=``）；
按家族关键字收窄 + 跨家族标记排除；桌面条目要求"家族 + 桌面标记"同时命中。

### 验证

```bash
python -m pytest tests/ -q      # 549 passed, 1 skipped（原 498 + 新增 51）
# Windows 条目：kernel .../pxe/soft/wimboot + 五件套 initrd + autounattend.xml
# Fedora 桌面：inst.repo=Fedora-Workstation-Live-41.iso
# openSUSE：install=<ISO> autoyast=…/autoyast.xml
# Ubuntu 桌面：url=ubuntu-24.04-desktop-amd64.iso + autoinstall
# ISO 指错：只有 Windows ISO 时 ubuntu/fedora-desktop/debian 均返回空
# 扫描：同一地址池 13.5s → 4.5s，服务端 90s deadline 兜底
```

### 现场使用前提

- **Windows**：上传 ``wimboot`` 到「文件分发 → soft」；导入 Windows ISO 后
  重新「导入/提取」，让 PE 引导链落到 ``<镜像目录>/x64/``；
  应答文件命名为 ``autounattend.xml`` 或 ``windows-autounattend.xml``。
  WinPE 起来后还需要安装源（ISO 经 SMB/HTTP 共享），这一步按现场方式接。
- **Ubuntu 桌面版**：导入 **desktop** ISO（不是 live-server），
  机器档案的 os_id 选 ``ubuntu-24.04-desktop``。


---

## 镜像分发配置：全量导入 + 全部 ISO 建菜单 + ESXi 支持（2026-11-07）

### 现场现象

「镜像分发配置」页上 **Ubuntu Desktop** 与 **VMware ESXi 7.0** 报
"未找到 vmlinuz 内核文件"，且菜单里缺条目、参数也不对。

三个独立原因：

1. **幽灵 ISO 记录**：``ubuntu-desktop-casper.iso`` 早被删掉，库里那一行还在、
   状态停在 error，页面照旧渲染它——这就是"Ubuntu Desktop 报错"的来源。
   ``scan_directory()`` 现在会按文件名对账，磁盘上没有的记录连同提取目录一并清掉。
2. **ESXi 根本没有 vmlinuz**：它的"内核"是 ``b.b00``（multiboot 镜像），
   外加 ``BOOT.CFG`` 的 ``modules=`` 行列出的一百多个 ``.V00`` 驱动。
   用 Linux 那套 vmlinuz+initrd 去提，必然报"未找到 vmlinuz"。
3. **菜单由模板引擎渲染**：现场保存过自定义模板（``test-tpl-3``），
   ``default_menu()`` 的改动不生效；模板条目又是存在库里的快照，
   新导入的 ISO 不会自己冒出来。

### 改动

**ESXi 端到端支持**

- 提取器新增 ``_extract_esxi()``：按 ISO 内相对路径提取 ``boot.cfg`` /
  ``bootx64.efi`` / ``mboot.c32`` / ``b.b00`` 与 boot.cfg 列出的全部模块
  （实测 7.0U3m 提到 95/98 个，另 3 个 ``.v01`` 驱动变体 ISO 里本来就没有，
  已从 boot.cfg 剔除，免得变成 404）。
- 新增 ``GET /pxe/esxi-boot.cfg?key=<目录>``：把 boot.cfg 里的
  ``/b.b00`` 改写成 ``http://<客户端可达地址>/pxe/images/<目录>/b.b00``。
  **渲染时按客户端地址算**，多网卡环境下每个客户端拿到自己绕得过去的地址。
- 菜单（``menu.py`` 与 ``menu_template.py`` 两条渲染路径都补）：
  UEFI 走 ``chain bootx64.efi -c <boot.cfg>``，BIOS 走
  ``kernel mboot.c32 -c <boot.cfg>``；``ks=`` 用 ESXi 的 kickstart 入口。

**全量导入 / 全量建菜单**

- 新增 ``POST /pxe-local/templates/{id}/sync-isos``：按当前 ready 的 ISO
  全量重建模板条目，并**保留**使用者在构建器里调过的内核参数 / 应答文件 /
  启用状态。已对现场的 ``test-tpl-3`` 执行过，条目 9 → 12（10 个 ISO 全覆盖）。
- ``image_versions.has_boot_files()`` 补认三种布局：Linux 的
  vmlinuz+initrd、Windows 新版 ``x64/``、ESXi 的 ``boot.cfg``+``b.b00``。
  漏认一种，菜单就少一批条目。
- ``_iso_dist()`` 的就绪判定按策略分别检查（ESXi 查 boot.cfg/b.b00/
  bootx64.efi/mboot.c32，Windows 查 x64/ 五件套或扁平 boot.wim），
  策略取值以当前家族映射表为准，不沿用库里的旧快照。
- 模板渲染路径上 Ubuntu（含桌面版）无论策略字段写成什么都走 live-ISO 引导
  （``root=/dev/ram0 ramdisk_size cloud-config-url=/dev/null`` + autoinstall），
  修掉"库里存 full-iso 的 Ubuntu 条目把无人值守参数丢掉"。

**Windows**：两条渲染路径都改成 wimboot 五件套 + autounattend.xml，
并兼容旧的扁平布局（给出"请重新提取"告警）。

### 验证

```bash
python -m pytest tests/ -q                     # 550 passed, 1 skipped
GET /api/pxe-local/isos                        # 10 个 ISO 全部 ready、missing 均为空
GET /pxe/menu.ipxe                             # 12 个条目（10 ISO + local + shell）
GET /pxe/esxi-boot.cfg?key=esxi-7.0            # 200，kernel/modules 全部为 http 绝对地址
GET /pxe/esxi-boot.cfg?key=../../etc/passwd    # 400
```

### 现场还需做

- **wimboot**：Windows 条目要 ``/pxe/soft/wimboot``，请上传该二进制到
  「文件分发 → soft」。
- **ESXi 的 ks**：要无人值守装 ESXi，在无人值守目录放 ``ks.cfg``
  （或 ``esxi.ks``），条目会自动带上。
- **各 Linux 的应答文件**：``/pxe/unattended`` 下按家族命名
  （``centos.ks`` / ``fedora-41.ks`` / ``autoyast.xml`` / ``user-data`` /
  ``ubuntu-24.04-user-data``），条目会自动猜；也可以在建购器里逐条指定。
- **新导入 ISO 后**：点一次「按 ISO 目录重建条目」（或调用
  ``POST /pxe-local/templates/{id}/sync-isos``），菜单才会出现新条目。


---

## 收尾三件事落地（2026-11-07）

### 1. wimboot 一键下载

- ``bootfiles`` 新增 ``SOFT_BOOT_FILES`` / ``soft_file_status()`` /
  ``download_soft_file()``：wimboot 不属于固件（放 TFTP 根会被当成固件下发），
  归到「文件分发 → soft」角色，复用"临时文件 → 校验 → 原子替换"那套下载流程。
- 新增 ``GET /pxe-local/soft-files``、``POST /pxe-local/soft-files/download``。
- 前端「引导文件（固件）」卡片下面多一张"引导辅助文件"表，缺失时给下载按钮。
- **已实际下载**：``data/pxe/images/soft/wimboot``（76064 字节，v2.9.0，
  SHA256 5f067ccdc4d0…），Windows 条目缺文件的问题消除。

### 2. 批量生成各系统应答文件

新增 ``tools_pxe/seed_answer_files.py``：按当前 ISO 目录一把生成全部家族级
应答文件，命名与 ``menu._guess_unattended`` / ``menu_template._guess_unattended``
的候选表严格对齐（否则生成了也匹配不上）。已对现场 10 个 ISO 执行，写入 13 个文件：

| 文件 | 用途 |
|---|---|
| ``centos.ks`` / ``alma.ks`` / ``openeuler.ks`` / ``kylin.ks`` | RHEL 系 kickstart |
| ``user-data`` / ``ubuntu-24.04-user-data`` / ``ubuntu-desktop-user-data`` | Ubuntu autoinstall（桌面版显式 ``source: id: ubuntu-desktop``） |
| ``autounattend.xml`` / ``windows-autounattend.xml`` | Windows |
| ``ks.cfg`` / ``esxi.ks`` | ESXi（VMware weasel 脚本） |
| ``preseed.cfg`` | Debian |

同时补了 **ESXi kickstart 生成器**（``unattended._generate_esxi_kickstart``）：
``vmaccepteula`` / ``install --firstdisk --novmfsondisk`` / ``rootpw --iscrypted`` /
``network --bootproto=static`` / ``reboot``，并在分发里**先于** RHEL kickstart
判家族——catalog 里 esxi 的 ``install_method`` 也写作 kickstart，不区分就会把
``%packages`` 那套发给 VMware 安装器。

顺带修了两处应答文件命名不一致：``menu_template._guess_unattended`` 缺
``esxi`` / ``ubuntu-desktop`` / ``sles`` 条目，且 openSUSE 用的是
``autoinst.xml`` 而生成的是 ``autoyast.xml``，永远匹配不上。

**已刷新 ``ubuntu-user-data``**：模板条目里显式选了这个旧文件（还是修复前的
内容），已用当前渲染器重新生成（1625 → 2802 字节）。

### 3. 导入 ISO 后自动建菜单条目

``iso_catalog.sync_default_menu_template()``：导入成功（含
``import_all_pending``）后自动把**默认菜单模板**的条目同步成当前 ready 的 ISO
列表。带递归保护，异常只记日志不影响导入本身。以后再导入新 ISO，
菜单条目自动出现，不用手工点重建。

### 验证

```bash
python -m pytest tests/ -q                     # 556 passed, 1 skipped
GET /api/pxe-local/soft-files                  # wimboot ready=True 76064B
GET /pxe/unattended/{ks.cfg,centos.ks,user-data,
                     ubuntu-desktop-user-data,autounattend.xml}   # 全部 200
GET /pxe/menu.ipxe                             # 12 条目，每条引用的应答文件
                                               # 实测全部可取（含 Ubuntu 的 nocloud seed）
```

### 现场备注

- ``data/pxe/unattended/`` 里还有两个**无人引用**的旧文件：
  ``centos-7.9-ks``、``ubuntu-user-data`` 之外的命名不规范产物；
  ``centos-7.9-ks`` 不在任何候选表里，可自行删除。
- 家族级应答文件用的是 **DHCP + 占位主机名 + 统一初始口令**（脚本里可改），
  真正的按机器渲染（静态 IP / 序列号 / 主机名）走 ``/pxe/user-data``，
  需要在「装机工作台 → 机器档案」登记。


---

## openEuler / Ubuntu Desktop 引导失败修复（2026-11-07）

### 现场现象

**openEuler 24.03**：dracut 转圈后掉进 emergency shell::

    anaconda: failed to fetch stage2 from
        http://192.168.142.1:8787/media/iso/openEuler-24.03-LTS-SP4-x86_64-dvd.iso
    dracut-initqueue: timeout, still waiting for following initqueue hooks:
        devexists-/dev/root.sh / dhclient-ens33.sh / kickstart.sh
    Warning: /dev/root does not exist
    Entering emergency mode.

日志里同时有一串 **``<iso>/.treeinfo`` / ``<iso>/images/install.img`` /
``<iso>/LiveOS/squashfs.img`` 的 404**——这是 dracut 把 ``inst.repo`` 的 URL
当成**目录**在探，而不是当成一个 ISO 文件。

**根因**：``/media/iso/{name}`` 只注册了 GET（``@router.get``），
**HEAD 落到 FastAPI 默认 404**。dracut 的 ``inst.repo`` 处理逻辑正是用 HEAD
判断"这个 URL 是一个文件还是一个目录"：HEAD 404 → 判定为目录 → 转而按目录
探 ``.treeinfo`` / ``LiveOS/squashfs.img`` → 全部 404 → "failed to fetch
stage2" → emergency shell。

**修法**：``@router.api_route(..., methods=["GET", "HEAD"])``。
实测修复后 HEAD 200、Range 206、``accept-ranges: bytes`` 正常。

**Ubuntu Desktop**：``wget: connection closed prematurely``（下了 1676M 就断）
之后 ``Unable to find a live file system on the network`` 掉进 BusyBox。

**根因**：``url=`` 引导要把整块 ISO 下进 tmpfs，而 ``ramdisk_size`` 写死
``3500000``（3.5GB）。Ubuntu Desktop 24.04 的 ISO 有 **5.8GB**，下到一半
tmpfs 就满了，连接被掐断。

**修法**：``menu._live_ramdisk_size()`` 按 ISO **实际大小 + 768MB 余量**算
（``menu.py`` 与 ``menu_template.py`` 两条渲染路径都改）。实测：

| ISO | 原 ramdisk | 现 ramdisk |
|---|---|---|
| ubuntu-24.04-live-server（2.6GB） | 3.5GB | 3.3GB |
| ubuntu-24.04-desktop（5.8GB） | 3.5GB | **6.4GB** |
| openEuler-24.03（4.6GB） | — | 5.3GB（提示需 ≥5GB 内存） |

顺带把 ISO 超过 4GB 时的内存需求写进内核命令行（``|| echo NEED-RAM>=6GB-for-...``），
机器内存不够时运维能在屏幕上看到"这块 ISO 需要多少内存"，
而不是只看到一句 "connection closed prematurely"。

### 改动文件

| 文件 | 改动 |
|----|----|
| `xibmc/api/routes/media.py` | `/media/iso/{name}` 支持 HEAD（dracut 靠它判断文件/目录） |
| `xibmc/pxe_local/menu.py` | 新增 `_iso_size()` / `_live_ramdisk_size()`；Ubuntu 条目的 ramdisk_size 按 ISO 大小算；RHEL 系条目超 4GB 给内存提示 |
| `xibmc/pxe_local/menu_template.py` | 同上（模板渲染路径） |
| `tests/test_install_source_dist.py` | **新增 8 例**（HEAD/Range、ramdisk 按大小算、两条渲染路径） |
| `tests/test_ubuntu_live_source.py` | 原断言写死 `ramdisk_size=3500000`，改为"按 ISO 大小推导" |

### 验证

```bash
python -m pytest tests/ -q      # 564 passed, 1 skipped（原 556 + 新增 8）
HEAD  /media/iso/openEuler-...iso   → 200（原 404）
GET   Range: bytes=0-1048575        → 206，content-range: bytes 0-1048575/4833935360
菜单  ubuntu-desktop-24-04          → ramdisk_size=6757776（6.4GB）
菜单  openEuler-24.03               → || echo NEED-RAM>=5GB-for-...
```

### 现场还需确认

openEuler 条目现在仍会把 **整块 4.6GB ISO 拉进内存** 再 loop 挂载
（``inst.repo=<iso>`` 的固有行为），因此目标机**至少需要 5GB 空闲内存**。
内存不够时会出现新的 "failed to fetch stage2"——那时有两种选择：

1. 换用 openEuler 的 **netinstall / everything 小 ISO**（几百 MB）；
2. 让我加一条"把 ISO 解压成 HTTP 目录树、``inst.repo`` 指向目录"的模式
   （不占内存，占磁盘，提取一次要几分钟）。


---

## ISO 整盘解包 + 解包目录独立配置（2026-11-07）

### 为什么

``inst.repo=<整块 ISO>`` 时 anaconda 要把整个 ISO 下进内存再 loop 挂载：
openEuler 24.03 的 4.6GB 就要 5GB+ 空闲内存，不够就报
``failed to fetch stage2`` 掉进 emergency shell（Red Hat 文档数字：
HTTP 源要 3 GiB 安装器内存，本地/NFS 源只要 1.5 GiB）。
而且 ISO-in-RAM 每台机器独占一份内存，**没法并行装**。

解包成 HTTP 目录树后：安装器按需读文件，内存降到几百 MB，多台可并行装，
解包产物还能顺带当 yum 源。

### 实现

**解包目录单独可配**

- 新 settings 键 ``pxe_local.tree_dir``，缺省 ``<data>/pxe/trees``；
  「PXE 服务配置」页可改（``GET/PUT /pxe-local/config`` 的 ``tree_dir`` 字段）。
- **不混在 ``pxe/images``**：images 放"够引导就行"的 vmlinuz/initrd，
  trees 放完整安装源，两者体积与生命周期都不同。
- 布局 ``<tree_root>/<ISO 名去扩展名>/``，多个 ISO 各自一个子目录互不覆盖。

**解包本身**（``xibmc/pxe_local/tree.py`` 新增）

- pycdlib 流式写出（256KiB 一块，不整块读进内存）；命名空间按
  **Joliet → Rock Ridge → ISO9660** 优先——ISO9660 的名字全大写
  （``.TREEINFO``），而安装器请求 ``.treeinfo``，大小写敏感的服务端上必 404；
- UDF / 非标准 ISO 在 Windows 上退回 ``Mount-DiskImage`` + ``robocopy``；
- 已存在的文件跳过，**支持断点续解**；
- 后台线程执行 + 进度轮询（同一时刻只允许一个解包任务）。

**存储与接口**

- ``pxe_isos`` 新增 ``tree_dir / tree_status / tree_files / tree_bytes /
  tree_error`` 五列（含旧库迁移）；
- ``GET /pxe-local/iso-trees``（总览）、``POST /pxe-local/isos/{id}/unpack``
  （启动）、``GET /pxe-local/isos/{id}/unpack``（进度）、
  ``DELETE /pxe-local/isos/{id}/tree``（删解包）；
- 新 serve 角色 ``tree`` → ``/pxe/tree/<目录>/...``，路径穿越照旧拦截。

**菜单自动切换**（``menu.py`` 与 ``menu_template.py`` 两条渲染路径）

- 解包就绪 → ``inst.repo=http://<base>/pxe/tree/<ISO名>/``；
- 未解包 → 退回整块 ISO，并保留"需要多少内存"的屏幕提示；
- 就绪判定要求磁盘上真有 ``.treeinfo`` / ``Packages`` / ``repodata``，
  目录建了但没解完不会指过去。

**前端**（镜像分发配置页）

- 汇总行显示解包目录与已解包的 ISO；
- 表格新增「解包（安装源）」列：已解包（体积/文件数/可复制的 repo URL）/
  解包中（实时进度条）/ 未解包；
- 行内操作加「解包 / 重新解包 / 删解包」。

### 顺手修掉的真实缺陷

两个 openEuler ISO 的 ``extracted_dir`` 都是 ``openeuler``（版本化目录之前
导入的旧数据），**互相覆盖 vmlinuz/initrd**——20.03 的菜单条目实际加载的是
24.03 的内核。已重新导入，现在是 ``openeuler-20.03`` / ``openeuler-24.03``
各自独立。

### 验证

```bash
python -m pytest tests/ -q                     # 575 passed, 1 skipped（原 564 + 新增 11）
# 实测解包 openEuler 24.03：2500 个文件 / 4.6GB，约 40s 完成
# GET /pxe/tree/openEuler-24.03-.../.treeinfo           → 200（399B，小写名保留）
# GET /pxe/tree/openEuler-24.03-.../repodata/repomd.xml → 200
# GET /pxe/tree/openEuler-24.03-.../images/install.img  → 200（882MB）
# Range: bytes=0-1048575                                 → 206
# GET /pxe/tree/../../etc/passwd                         → 404（穿越拦截）
# 菜单：openEuler 24.03 / 20.03 → inst.repo=/pxe/tree/<name>/（无内存提示）
#       CentOS / Kylin / AlmaLinux → 仍为整块 ISO + NEED-RAM 提示
```

### 现场使用

- 页面上点「解包」即可；磁盘紧张时先「删解包」（只删解包树，不动 ISO）。
- 建议至少把**批量装机的主力系统**解包：既省客户端内存，又能多台并行装。
- 磁盘预算：解包后 ≈ ISO 大小（openEuler 24.03 约 4.6GB）。
- 换解包目录后旧的解包产物**不会自动迁移**，需要重新解包。

---

## Ubuntu Desktop PXE 引导后卡在 cloud-init/snapd 修复（2026-11-09）

> **后续修正（见本文末尾「live-server ISO 与 desktop ISO 的本质差异」）**：
> 本节定位到的"缺 source.id / 应答文件是旧模板"两个问题属实并已修复，
> 但它们**不是**卡死的根因。真正的根因是 desktop ISO 的安装器本身是 snap、
> live 会话要种完约 1GB 预置 snap 才能起来；无人值守桌面已改为走
> live-server ISO + apt 装桌面，``source.id`` 也不再默认下发。

### 现场现象

PXE 选「Ubuntu Desktop (autoinstall)」后，客户端一路正常：

    取菜单 → vmlinuz / initrd.img → netboot=nfs 挂解包树 → casper 起 live 会话

然后屏幕停在 live 会话的 systemd 启动阶段不动::

    Starting cloud-init.service - Initial cloud-init job (metadata service crawler)...
    [FAILED] Failed to start snapd.seeded.service - Wait until snapd is fully seeded.
    [FAILED] Failed to start snapd.service - Snap Daemon.
    Starting snapd.service - Snap Daemon..

装机进度条始终不出现。服务端日志显示引导链路本身是全通的：

    GET /pxe/menu.ipxe                                  200
    GET /pxe/images/ubuntu-desktop-24.04/vmlinuz        200
    GET /pxe/images/ubuntu-desktop-24.04/initrd.img     200
    GET /pxe/unattended/ubuntu-desktop-user-data/meta-data    200
    GET /pxe/unattended/ubuntu-desktop-user-data/user-data    200
    GET /pxe/unattended/ubuntu-desktop-user-data/vendor-data 200

（没有 ``GET /media/iso/ubuntu-24.04-desktop-amd64.iso`` 记录 → 走的是 NFS 解包树，
不是 ``url=`` 整块 ISO 进 tmpfs 那条老路。）

### 根因

卡点不在引导链，在**实际下发给桌面机的应答文件**是旧模板，缺三样东西：

1. **没有 ``source: id:``**。24.04 桌面 ISO 的安装器是 subiquity 的 desktop 变体，
   安装源写在 ``casper/install-sources.yaml`` 里，本 ISO 有两个：
   ``ubuntu-desktop-minimal``（``default: true``）和 ``ubuntu-desktop``（完整桌面，
   5.6GB squashfs）。不给 ``source`` 时装的是 minimal 源，桌面要靠 apt 再拉
   ``ubuntu-desktop`` 元包——内网 PXE 没有外网时这一步能卡几个小时，屏幕就停在
   live 会话/安装器初始阶段。
2. **``packages`` 里列了 ``ubuntu-restricted-extras``**。它会拉
   ``ttf-mscorefonts-installer``，那个包的 postinst 要交互接受 EULA，
   autoinstall 下直接卡住不动。
3. ``tools_pxe/seed_answer_files.py`` 的桌面家族计划里写了 ``user-data``，
   而 ubuntu（服务器）家族的候选表第一个就是 ``user-data``——桌面版把它覆盖掉，
   服务器条目反而拿到桌面应答文件（同样没有 ``source.id``，服务器上装 GNOME）。

### 修法

| 文件 | 改动 |
|----|----|
| `xibmc/unattended.py` | 桌面分支显式输出 ``source: {id: ubuntu-desktop}``（可用 ``extra_params.desktop_source_id`` 覆盖）；``packages`` 只留真正的附加包（openssh-server/curl/wget/vim），不再列 ``ubuntu-desktop`` / ``ubuntu-restricted-extras`` |
| `tools_pxe/seed_answer_files.py` | 桌面家族不再认领 ``user-data``（归还服务器家族） |
| `data/pxe/unattended/ubuntu-desktop-user-data` | 按修复后的生成器重新生成（实际下发的那份） |
| `data/pxe/unattended/user-data` | 被桌面版污染，按服务器版重新生成 |
| `data/unattended/ubuntu-desktop-user-data` | 同步重新生成 |
| `data/unattended/user-data` | 删掉 ``error-commands`` 里未渲染的 ``{{NETWORK}}`` 占位符和伪代码 |
| `tests/test_boot_menu_multi_os.py` | 原「桌面版必须带 ubuntu-desktop 元包」断言改为断言 ``source.id`` / 不带元包 / apt 镜像显式 |
| `tests/test_seed_answer_files.py` | **新增**：桌面家族不得认领 ``user-data`` |

### 验证

```bash
python -m pytest tests/ -q      # 644 passed, 1 skipped（+ 新增 3 例）
# 实际下发内容（GET /pxe/unattended/ubuntu-desktop-user-data/user-data）：
#   source: {id: ubuntu-desktop}      ← 新增，桌面随 squashfs 装，不依赖外网
#   packages: [openssh-server, curl, wget, vim]
#   apt.mirror-selection.primary: aliyun / tencent / archive（内网可换）
# 服务器条目下发（GET /pxe/unattended/user-data/user-data）：无 source、无桌面包
```

### 现场使用

- 重新生成家族级兜底文件：``python tools_pxe/seed_answer_files.py --force``。
- 换桌面源（例如机器档案选桌面 ISO 但菜单指到 live-server）：
  机器档案的 ``extra_params.desktop_source_id`` 改成对应 id
  （查 ISO 里 ``casper/install-sources.yaml`` 的 ``id``）。
- 排查同类卡死：客户端按 ``Ctrl+Alt+F2`` 看 ``journalctl -u subiquity``，
  或看 ``/var/log/installer/``；引导链路是否通则看服务端
  ``GET /pxe/unattended/<seed>/user-data`` 是否 200。

---

## Ubuntu Desktop PXE 卡住 · 服务端取证结论（2026-11-09 晚）

### 现象升级

同一台机器反复卡在 live 会话阶段，且内核开始报 hung task::

    Starting sysstat-collect.service - system activity accounting tool..
    INFO: task sadc:1909 blocked for more than 122 seconds.
    Tainted: P  6.8.0-31-generic
    INFO: task sadc:1909 blocked for more than 245 seconds.

### 服务端取证（这次是拿数据排除了服务端）

| 证据 | 来源 | 结论 |
|----|----|----|
| ``received 7854 / replied 7854 / errors 0`` | ``/api/pxe-local/status`` 的 nfs.stats | 每个请求都有应答，**没有丢包、没有丢应答** |
| 最后一个 read 停在 16:40:06，之后客户端零请求 | ``logs/nfs_rpc.log`` | 客户端**自己停的**，不是在等服务端——若在等服务端，会看到重传（日志按收到的每个请求记录） |
| MOUNT → fsinfo → lookup/readdir → read 序列完整 | 同上 | 挂载和目录遍历都正常 |
| 读的是 ``casper/minimal.squashfs``、``minimal.standard.live.squashfs``、``minimal.standard.squashfs`` | 传输监控 | live 会话在按需缺页读 squashfs 层，符合预期 |

→ **卡点在客户端**：hung task 是 D 状态等 I/O，而服务端没有未应答请求，等的是别的东西
（内存/缺页或本地盘）。桌面版 live 会话（GNOME + snapd）是最重的 live 环境，
NFS 根让每次缺页都变成一次网络往返，内存不够时就会表现成 snapd/sysstat 起不来 +
内核 hung task + 屏幕停在 cloud-init 那段。

### 已做的改动

| 文件 | 改动 |
|----|----|
| `xibmc/pxe_local/menu.py` / `menu_template.py` | 桌面 NFS 条目追加 ``|| echo NEED-RAM>=4GB-for-ubuntu-desktop-live-session``，与 ``url=`` 路径已有的 NEED-RAM 提示一致 |

### 现场待确认（决定下一步）

1. 机器内存：桌面 live 会话 **≥4GB**（8GB 稳）。VMware 虚拟机把内存调到 4GB 以上再试。
2. 安装器是不是已经在跑：24.04 桌面安装器是图形界面，走 VGA/BMC 远程卡输出；
   如果只看 IPMI SOL/串口，会误以为"卡住"（systemd 打完日志就没下文了）。
   日志里 ``Stopping NetworkManager.service`` 正是 subiquity 接管网络的动作，
   说明安装器已经起来过。
3. 抓决定性证据：卡住时按 ``Ctrl+Alt+F2`` 开个 shell，执行
   ``dmesg \| tail -60``（hung task 的调用栈会说明卡在等什么）、
   ``free -m``、``journalctl -u snapd -u cloud-init --no-pager \| tail -50``。

---

## live-server ISO 与 desktop ISO 的本质差异 · 桌面无人值守修复（2026-11-09 深夜）

### 一、两个 ISO 差在哪儿（证据：解包树里的 casper 清单）

| | live-server 24.04 | desktop 24.04 |
|----|----|----|
| 安装器 | subiquity（**snap 形式预置**：``snap:subiquity stable/ubuntu-24.04``） | ``snap:ubuntu-desktop-bootstrap``（subiquity 后端 + Flutter UI，snapcraft.io 实锤） |
| live 会话 | 最小系统，无 GNOME | 完整 GNOME 桌面会话 |
| casper 分层 | ``ubuntu-server-minimal.squashfs`` + ``ubuntu-server.installer*.squashfs`` | ``minimal.squashfs`` + ``minimal.standard.live.squashfs`` + 语言层 |
| 安装源（install-sources.yaml） | ``ubuntu-server-minimal``（默认）/ ``ubuntu-server`` | ``ubuntu-desktop-minimal``（默认）/ ``ubuntu-desktop`` |
| 预置 snap 总量 | snapd + subiquity ≈ **100MB** | snapd + firefox + gnome-42-2204 + core22 + thunderbird + snap-store + bare + firmware-updater + gtk-common-themes + snapd-desktop-integration + ubuntu-desktop-bootstrap ≈ **1GB** |
| 无人值守可行性（内网/NFS） | 秒级 seed 完，安装器直接可用 | **snapd 要种完 1GB snap 才能起来**，NFS 根下必然卡死 |

### 二、无人值守脚本的差异

| 项 | live-server | desktop（修复后） |
|----|----|----|
| `autoinstall:` 骨架 | 相同（version/identity/network/storage/late-commands） | 相同 |
| `source.id` | 不写（默认 ``ubuntu-server-minimal``） | **不写**——服务器 ISO 上没有 ``ubuntu-desktop`` 这个源，写了直接报错 |
| 桌面从哪来 | —— | ``packages: [ubuntu-desktop]`` 经 apt 装（canonical/autoinstall-desktop 官方示例同款） |
| `packages` 附加包 | 运维工具 | ``ubuntu-desktop`` + openssh-server/curl/wget/vim |
| apt 镜像 | 必须显式列（aliyun/tencent/archive） | 同左，且更重要——桌面 ~2GB 包全走 apt |
| 不能有的键 | —— | ``ubuntu-restricted-extras``（拉 ttf-mscorefonts-installer，postinst 要交互接受 EULA，autoinstall 下卡死） |

### 三、卡在 snapd 的根因（本次现场）

boot 链路一直是通的（NFS 7854/7854 全应答、0 错误），卡的是**桌面 live 会话自己**：

1. desktop ISO 的安装器是 snap，live 会话开机要先让 snapd 把基础层预置的约 1GB
   snap 全部种完（firefox/gnome-42/core22/thunderbird/snap-store…）；
2. 根在 NFS 上，每次挂 snap 的 squashfs 都是网络往返，snapd 起不来 →
   ``snapd.service`` / ``snapd.seeded.service`` 反复失败重启；
3. I/O 被种子过程吃满 → 其它任务（sadc/sysstat）D 状态阻塞 → 内核报 hung task；
4. 屏幕就停在 ``Starting snapd.service - Snap Daemon..`` 那段不动，
   而安装器（也是个 snap）永远没被拉起来。

live-server ISO 只预置 snapd + subiquity 两个小 snap，几秒种完——这就是
"server 条目能装、desktop 条目卡死"的根本原因，跟内存、网络都没关系。

### 四、修法

无人值守桌面装机改走 **live-server ISO + apt 装桌面**：

| 文件 | 改动 |
|----|----|
| `xibmc/pxe_local/menu.py` | ``_pick_live_server_iso`` 桌面条目优先挑 live-server ISO（没有才退回 desktop ISO）；桌面条目改用 server ISO 的镜像目录取内核/initrd（casper 与内核必须同源，否则 live 会话起不来） |
| `xibmc/pxe_local/menu_template.py` | 同上（模板渲染路径） |
| `xibmc/unattended.py` | 桌面分支不再写 ``source.id``（服务器 ISO 上无此源，写了直接失败）；``packages`` 改回 ``ubuntu-desktop`` + 少量工具；``extra_params.desktop_source_id`` 仍可显式覆盖 |
| `data/pxe/unattended/ubuntu-desktop-user-data` 等 | 按新生成器重新生成 |
| `tests/` | 桌面条目断言改为 live-server ISO + server 内核目录；补 desktop-ISO 回退用例；应答文件断言改为"有 ubuntu-desktop 元包、无 restricted-extras、无 source" |

### 验证

```bash
python -m pytest tests/ -q      # 650 passed, 1 skipped
# 菜单 install-ubuntu-desktop 实际输出：
#   kernel .../pxe/images/ubuntu-24.04/vmlinuz ip=dhcp netboot=nfs
#          nfsroot=192.168.142.1:/ubuntu-24.04-live-server-amd64 ...
#          autoinstall ds=nocloud-net;s=.../ubuntu-desktop-user-data/
#          || echo NEED-RAM>=4GB-for-ubuntu-desktop-install
# 下发应答文件：packages: [ubuntu-desktop, openssh-server, curl, wget, vim]，
#              apt 镜像 aliyun/tencent/archive，无 source 段
```

### 现场注意

- 桌面现在由 apt 装（约 2GB），**PXE 网络必须能到达 apt 镜像**；
  完全离线环境要么配内网 mirror（``extra_params.apt_mirrors``），要么放弃无人值守桌面。
- 仍然想用 desktop ISO（例如机器能上外网、想要新版安装器体验）：
  在机器档案 ``extra_params.desktop_source_id`` 填 ``ubuntu-desktop``，
  并接受它要先种 1GB snap、机器内存建议 8GB 以上。

---

## Ubuntu autoinstall 卡在 "Continue with autoinstall? (yes/no)" 修复（2026-11-09 深夜）

### 现场现象

PXE 引导后 user-data 拉到了、autoinstall 段也跑了，但装到一半停下来要人回答::

    start: subiquity/Updates/apply_autoinstall_config:   finish: ...
    start: subiquity/Late/apply_autoinstall_config:      finish: ...
    start: subiquity/Shutdown/apply_autoinstall_config:  finish: ...
    finish: subiquity/apply_autoinstall_config:
    start: subiquity/Install/install/configure_apt: configuring apt
    Confirmation is required to continue.
    Add 'autoinstall' to your kernel command line to avoid this
    Continue with autoinstall? (yes/no)

### 根因：autoinstall 参数放到了 `---` 之后

菜单原来拼成::

    ip=dhcp netboot=nfs nfsroot=... cloud-config-url=/dev/null --- autoinstall ds=nocloud-net;s=.../

casper 对 `---` 的约定（Debian 安装手册原文）：**最后一个 `---` 之后的内核参数会被
复制到安装后的 bootloader 设置**。官方 ISO 自己的 grub.cfg 就是
``linux /casper/vmlinuz --- quiet splash``——quiet splash 是带给装机后系统的。
安装器自己的参数放到 `---` 之后有两个后果：

1. subiquity 不把 ``autoinstall`` 当作内核命令行参数 → 配置是从数据源拿到的，
   于是要求人工确认才肯继续装机（就是上面那个 yes/no）；
2. ``autoinstall ds=nocloud-net;s=http://192.168.142.1:8787/...`` 会被抄进装机后
   系统的 GRUB_CMDLINE，装好的机器每次开机都去拉一遍 user-data。

cloud-init 读的是原始 ``/proc/cmdline``，所以放错位置时 user-data 照样能拉到、
autoinstall 段也照跑，只是 subiquity 不认账——现场只看到一个确认框，极难查。

### 修法

两条渲染路径都把无人值守参数移到 `---` **之前**，`---` 收尾且后面不留参数：

| 文件 | 改动 |
|----|----|
| `xibmc/pxe_local/menu.py` | NFS 与 url= 两个分支：``... autoinstall ds=nocloud-net;s=... ---`` |
| `xibmc/pxe_local/menu_template.py` | 同上（模板渲染路径，4 处） |

修正后的内核行（线上实测）：::

    kernel .../ubuntu-24.04/vmlinuz ip=dhcp netboot=nfs nfsroot=192.168.142.1:/ubuntu-24.04-live-server-amd64 \
        cloud-config-url=/dev/null autoinstall ds=nocloud-net;s=http://192.168.142.1:8787/pxe/unattended/ubuntu-user-data/ ---

（``pxe_server.py`` 的远程后端菜单本来就没有 ``---``，``hierarchy.py`` /
``grubcfg.py`` / ``profiles.py`` 只产出参数字符串、由调用方拼行，均无需改动。）

### 验证

```bash
python -m pytest tests/ -q      # 666 passed, 1 skipped（原 661 + 新增 5）
# tests/test_autoinstall_cmdline_order.py（新增）：
#   NFS 条目 / url= 回退条目 / 桌面条目 / 无应答文件条目 / 模板渲染路径
#   全部断言 autoinstall 与 ds=nocloud-net 在 ` ---` 之前，且 `---` 之后
#   除 iPXE 命令链（|| echo 内存提示）外没有参数
# 线上菜单（GET /api/pxe-local/menu）实测输出同上
```

---

## curtin extract 之后崩 "An error occurred" 修复（2026-11-09 深夜）

### 现场现象

确认框问题解决后，装机继续往下走，然后崩在 curtin 抽镜像那一步::

    subiquity/Install/install/curtin_install/run_curtin_step/cmd-install/stage-extract:
        acquiring and extracting image from cp:/tmp/tmpXXXX/mount
    subiquity/Install/install/curtin_install:finish:
    finish: subiquity/Install/install:
    An error occurred. Press enter to start a shell

服务端取证：客户端只取了 user-data/meta-data/vendor-data，**没有 install-done
回调**（说明 late-commands 没跑到，崩在装机中途）；解包树用 ISO 自带
``md5sum.txt`` 全量校验 287 个文件全对，排除树损坏。

### 根因：默认安装源是分层镜像，NFS 根上抽不动

live-server 24.04 的 ``casper/install-sources.yaml``：::

    - id: ubuntu-server-minimal      path: ubuntu-server-minimal.squashfs
      type: fsimage            size: 598265856        # 单层
    - default: true
      id: ubuntu-server              path: ubuntu-server-minimal.ubuntu-server.squashfs
      type: fsimage-layered   size: 1052786688       # 分层：基础 + 增量层

user-data 没写 ``source`` 时走默认的 ``ubuntu-server``——**fsimage-layered**，
curtin 要先把基础 squashfs 和增量层 overlay 起来再抽取；``netboot=nfs`` 现场
根文件系统在只读 NFS 上，这一步直接崩，表现就是 extract 之后
"An error occurred. Press enter to start a shell"。

``ubuntu-server-minimal`` 是 ``type: fsimage`` 的**单层**镜像：cp + 解包一条路
走到黑，570MB（未压缩）也比默认的 1GB 小一半，NFS 流量和客户端内存都省。
桌面/额外软件本来就走 apt，最小基座不影响结果。

### 修法

| 文件 | 改动 |
|----|----|
| `xibmc/unattended.py` | Ubuntu autoinstall 一律显式输出 ``source: {id: ubuntu-server-minimal}``；``extra_params.source_id``（兼容旧键 ``desktop_source_id``）可覆盖 |
| `data/pxe/unattended/{ubuntu-desktop-user-data,user-data,ubuntu-user-data,ubuntu-24.04-user-data}`、`data/unattended/{...}` | 按新生成器重新生成 |
| `tests/test_boot_menu_multi_os.py` | 新增"安装源必须是单层 fsimage"与"source_id 可覆盖"两例；原"服务器版无 source"断言改为新语义 |

### 验证

```bash
python -m pytest tests/ -q      # 667 passed, 1 skipped
# 下发内容实测：source: {id: ubuntu-server-minimal}，desktop 条目另有
#              packages: [ubuntu-desktop, openssh-server, curl, wget, vim]
```

### 现场待确认

- 若还崩，在崩溃后的 shell 里抓真错误（这一步是分层/单层之外的原因）::

      cat /var/log/installer/curtin-install.log | tail -40
      cat /var/log/installer/curtin-curthooks.log | tail -40     # 分区/挂载
      cat /var/log/installer/subiquity-server-debug.log | tail -60

  常见两类：① 分区失败（虚拟机磁盘太小——desktop 安装建议 ≥25GB，或盘上有
  残留 RAID/文件系统签名）；② apt 拉不到包（PXE 网络到不了镜像，此时把
  ``extra_params.apt_mirrors`` 换成内网可达源，或先不装 ubuntu-desktop）。

---

## "Continue with autoinstall? (yes/no)" 确认框 · 源码级定位（2026-11-09）

### 这个提示是做什么

subiquity 装机前的人工确认：它发现 autoinstall 配置是从 **cloud-init 数据源**拿到的，
而内核命令行里没有 `autoinstall` 关键字，于是停下来问一句，防止一张来路不明的
user-data 把机器盘刷掉。判定代码在 subiquity 源码里写得很直白：

```python
# subiquity/server/controllers/install.py  install()
if not self.app.interactive:
    if "autoinstall" in self.app.kernel_cmdline:
        await self.model.confirm()                 # 自动确认，不提示
self.app.update_state(ApplicationState.NEEDS_CONFIRMATION)
if await self.model.wait_confirmation():            # 否则客户端弹 yes/no
    break
```

`app.kernel_cmdline` 的来源：

```python
# subiquity/cmd/server.py
with open("/proc/cmdline") as fp:
    cmdline = fp.read()
# CommandLineParams.from_cmdline：shlex.split 后，无 "=" 的进 _tokens
def __contains__(self, item): return item in self._tokens
```

所以条件是：**/proc/cmdline 里必须有一个独立的 `autoinstall` 词**（不能写成
`autoinstall=xxx`，那样会进 _values，`in` 判断为 False）。

`interactive` 由 user-data 里的 `interactive-sections` 决定：不写就是 False
（全自动），写了哪些段就只那些段交互。我们不写，所以只差内核关键字这一下。

### `---` 的位置对这一步没有影响（纠正上一轮的结论）

上一轮按"`---` 之后 subiquity 不认"把参数挪到了 `---` 前。查源码后确认：
`from_cmdline` 直接 `shlex.split` 整个 `/proc/cmdline`，**不拆 `---`**；casper 的
`scripts/casper` 也只读 `/proc/cmdline`、不改写，也不 kexec。所以 `---` 位置只决定
"哪些参数被抄进装机后系统的 bootloader"（官方 ISO 的 `--- quiet splash` 即此用法），
与确认框无关。挪到前面仍然是对的（避免污染装机后 GRUB），但不是消除确认框的原因。

### 回答 yes 之后的 `[Errno 5] Input/output error: 'systemd-run'`

subiquity 跑所有命令都走 `systemd-run --wait --same-dir ...`
（`subiquity/server/runner.py` 的 SystemdRunWrapper），configure_apt 也要走它。
Python 的 `OSError [Errno 5]` 出现在 **exec 阶段**，意思是
`/usr/bin/systemd-run` 这个可执行文件没能从文件系统读出来——live 根是 NFS 上的
squashfs（loop over NFS），所以这是 **NFS 读失败 / 挂载降级**，或**内存耗尽**
（live 会话把内存吃光后 exec 同样失败）。与确认框是两个独立问题。

### 本轮改动

| 文件 | 改动 |
|----|----|
| `xibmc/pxe_local/menu.py` | `autoinstall` 挪到内核行**第一个参数**（URI 之后），`ds=nocloud-net` 保持在 `---` 之前 |
| `xibmc/pxe_local/menu_template.py` | 同上（模板渲染路径，两处） |
| `tests/test_nfs_menu.py`、`test_boot_menu_multi_os.py`、`test_autoinstall_cmdline_order.py` | 断言改为"autoinstall 打头且只出现一次 + ds= 在 ` ---` 前" |

### 现场待确认（一条命令定位）

修完后重新 PXE。若仍弹确认框，在 "Press enter to start a shell" 的 shell 里执行::

    cat /proc/cmdline

- 输出里没有 `autoinstall` → 内核没收到（iPXE/引导链问题，把输出发我）；
- 有 `autoinstall` 却仍弹框 → 是别的原因（例如 systemd-run 那条 EIO 把装机中断了）。

同一 shell 里再跑 `free -m` 和 `dmesg | tail -30`：后者看有没有 nfs/rpc 错误，
能顺带解释 `systemd-run` 的 EIO。

---

## NFS READ 路径返 NFS3ERR_IO 导致 exec 报 [Errno 5] 修复（2026-11-09）

### 现场现象（源码级定位）

装机走过确认框、extract、curthooks、装内核，然后在 curthooks 之后崩::

    subiquity/Install/install/curtin_install:  finish
    An error occurred. Press enter to start a shell
    Traceback (most recent call last):
      File ".../subiquity/client/client.py", line 264, in noninteractive_watch_app_state
      File ".../os.py", line 575, in execvp
      File ".../os.py", line 598, in _execvpe
    OSError: [Errno 5] Input/output error

subiquity 客户端源码（`subiquity/client/client.py`）：::

    if app_state == ApplicationState.ERROR:
        print("An error occurred. Press enter to start a shell")
        await run_in_thread(input)
        os.execvp("/bin/bash", ["/bin/bash"])      # ← 这里 EIO

即：装机进入 ERROR 态 → 客户端想拉个 shell 给人看 → **exec /bin/bash 失败**。
live 根是 NFS 上的 squashfs，exec 失败就是**这个二进制没能从 NFS 读出来**。
（早先 `configure_apt` 阶段的 `[Errno 5] 'systemd-run'` 是同一个病根：另一个 exec。）

### 根因：我们的 NFS 服务把任何本地 OSError 都回成 NFS3ERR_IO

旧 `_nfs_read`：::

    try:
        with open(path, "rb") as f:
            f.seek(offset); data = f.read(count)
    except OSError:
        return pack_uint(NFS3ERR_IO)      # ← 一律硬 I/O 错误

两个问题叠在一起：

1. **每次 READ 都 open→seek→read→close**。装机时客户端顺序读 1.7GB 的 squashfs
   ≈ 五万次开闭，32 个 UDP 工作线程并发下 Windows 上很容易撞到瞬时
   EMFILE / 共享冲突；
2. **错误码一律 NFS3ERR_IO**。Linux nfs 客户端把 NFS3ERR_IO 当**硬 I/O 错误**，
   读到的那一页被标记成坏页，exec 直接 EIO——于是随机文件读不出、/bin/bash 与
   systemd-run 都起不来，装机在 curthooks 之后莫名崩掉。

### 修法

| 位置 | 改动 |
|----|----|
| `xibmc/pxe_local/nfsd.py` `_read_at()` | **新增**：线程内 fd 缓存（每线程自己的句柄 + `lseek/read`，位置读取才线程安全）+ 瞬时错误重试 3 次 |
| `_nfs_read()` | 改走 `_read_at`；读失败/stat 失败都记一条 error 日志（含路径、偏移、errno、映射后的 NFS3 状态码） |
| `_nfs_errno()` | **新增**：errno → NFSv3 状态码（ENOENT→NOENT、EACCES/EPERM→ACCES、EISDIR→ISDIR、ESTALE/EBADF→STALE…），不再一律 IO |
| `stop()` | 关掉当前线程的缓存句柄 |

**Windows 专属坑（实测踩到）**：`os.open()` 默认**文本模式**，`os.read` 会把
`0x1A`(Ctrl+Z) 当 EOF——squashfs / deb 里遍地都是这个字节，实测读到第 26 个字节
就停。所以 `os.open` 必须带 `O_BINARY`。原有 `open(path,"rb")` 不受影响
（Python 的 open 内部会置 O_BINARY），是这次改缓存时才引入的，已用跨 0x1A 的
回归用例钉住。

### 验证

```bash
python -m pytest tests/ -q      # 683 passed, 1 skipped（原 677 + 新增 6）
# tests/test_nfsd.py::TestReadPath（新增）：
#   跨 0x1A 读、全文件顺序读逐段比对、300 次读后句柄数不涨、
#   文件缺失→NOENT、目录→ISDIR、errno 映射表
# 线上复核：32K 读含 0x1A 的 1MB 文件，内容逐字节正确
```

### 现场待确认

重装一次。若仍崩，`logs/nfs_rpc.log` 里现在会留下
`NFS READ 失败 <路径>@<偏移>+<长度>：errno=... → NFS3 status=...`，
那一行直接说明是哪个文件、什么错误；同时客户端 shell 里 `dmesg | tail -30`
看 nfs 客户端侧报什么。

---

## 无人值守脚本增加装机前擦除目标盘签名（2026-11-09）

### 为什么

反复装机时，上一次被打断的装机会在盘上留下半截分区表 / LVM / RAID 元数据。
curtin/probert 探测块设备时解析到这种不一致的元数据会直接抛异常——现场表现：::

    finish: subiquity/apply_autoinstall_config:
    An error occurred. Press enter to start a shell
    Subiquity/ErrorReporter/1794224472.03219961.block.probe-fail/ad_info:
        written to /var/crash/1794224472.03219961.block.probe.fail.crash

该机器当天已 PXE 启动上百次，每次都在跑 `storage: layout: lvm`，盘上几乎必然有残尸。

### 修法

`xibmc/unattended.py` 新增 `_wipe_disks_block()`，在 user-data 里输出
``early-commands``（装机最早期跑，curtin 动盘之前）：::

    early-commands:
      - |
        #!/bin/sh
        # auto 模式：只在"唯一一块本机盘"时擦，多盘就跳过（防误伤数据盘）
        ... 枚举 /sys/block/*，跳过 loop/sr/ram/dm/md/zram、可移动设备
        targets="$local_disks"
        for dev in $targets; do
            grep -q "^$dev " /proc/mounts && continue     # 已挂载不碰
            wipefs -a "$dev"                              # 只擦签名，不 dd
        done

安全边界：

- **默认 `auto` 只擦唯一一块本机盘**；多盘时不擦并打印提示，避免误伤数据盘；
- 机器档案 `extra_params.wipe_disks` 可覆盖：
  列表/逗号分隔字符串（如 `["/dev/sda","/dev/nvme0n1"]`）→ 只擦列出的设备；
  `off` / `none` / `false` / `False` → 完全跳过；
- 跳过可移动设备与**已挂载**设备（live 根在 NFS 上，本机盘正常不挂载）；
- 只跑 `wipefs -a`（擦 magic 签名），不 dd 整盘。

### 验证

```bash
python -m pytest tests/ -q      # 705 passed, 1 skipped（原 683 + 新增 22）
# tests/test_wipe_disks.py（新增 22 例）：
#   默认 auto 的单盘判定 / 跳过 removable+mounted+非物理设备 / 只 wipefs 不 dd、
#   显式设备列表（列表与分号字符串）、列了设备也仍查挂载、
#   8 种关闭写法全部不出 early-commands、7 种开启写法都出、空列表退化为无操作、
#   其余配置段（source/storage/late-commands）不受影响
# 线上复核：GET /pxe/unattended/ubuntu-desktop-user-data/user-data 含完整擦除段
```

### 现场待确认

`early-commands` 跑在 curtin 之前，但 **subiquity 自己的块设备探测可能更早**——
若重新装机后仍报 `block.probe-fail`，说明脏盘卡在探测那一步，early-commands
来不及救。那种情况在 installer 的 shell 里手动擦一次即可：::

    lsblk                      # 确认盘名
    wipefs -a /dev/sda         # 或 dd if=/dev/zero of=/dev/sda bs=1M count=64
    reboot                     # 重新 PXE，之后每次装机都会自动擦

---

## `subiquity/Install/install` 退 100（ubuntu-desktop 下载不到）修复（2026-11-10）

### 现场现象

autoinstall 走过确认框、extract、curthooks、装内核，然后在装目标包这一步崩::

    subiquity/Install/install: Command '['systemd-run', '--wait', '--same-dir',
      ... '--download-only', '--', 'ubuntu-desktop']'
      returned non-zero exit status 100
    finish: subiquity/Install/install
    start:  subiquity/ErrorReporter/...install_fail/add_info
    An error occurred. Press enter to start a shell

### 定位：失败的是 apt 在 target 里下载包

subiquity 对 ``packages:`` 里每个包跑一次
（``subiquity/server/controllers/install.py`` 的 ``install_package``）::

    curtin system-install -t /target --download-only -- ubuntu-desktop

apt 失败返回 **100**，重试 3 次后抛出 → ``Install/install`` 失败。
基础系统之所以能装完：``source: ubuntu-server-minimal`` +
``fallback: offline-install`` 让它退回用 ISO 装；而 ``ubuntu-desktop``
**不在 live-server ISO 里**，必须 apt 联网拉——这就是分界点。

### 根因：PXE 网段没有外网出口（不是 PXE 配置问题）

| 检查 | 结果 |
|---|---|
| ``Get-NetIPInterface`` | 所有 IPv4 网卡 ``Forwarding=Disabled``（只有 Mihomo 代理 TUN 是 Enabled）→ 主机**不在 PXE 网段与互联网之间路由/NAT** |
| 路由表 | ``192.168.142.0/24`` 仅 on-link；**没有 192.168.1.0/24 的路由** |
| DHCP 下发的 DNS ``192.168.1.222`` | ping 100% 丢包，不可达 |
| 主机自己的域名解析 | 走 Mihomo 假 IP（``198.18.0.78``），只接管主机自身流量 |

客户端网关就是控制台自己，主机不转发、DNS 又是死的 ⇒ 客户端完全出不去网。
而主机直连 aliyun 是通的（Release 200 / 0.6s），**"主机能上网"掩盖了
"客户机上不了网"**——这是这个坑最难查的地方。

### 修法：控制台变成 apt 镜像，代客户端取包

| 文件 | 改动 |
|---|---|
| `xibmc/api/routes/local_pxe.py` | **新增** ``GET/HEAD /apt/{path:path}``（``serve_apt_mirror``）：apt 归档反向代理。流式转发不落盘（deb 动辄上百 MB）；只代取**固定上游**的 ``dists/ pool/ indices/`` 三类路径，上游来自设置项 ``pxe_local.apt_upstream`` / 环境变量 ``XIBMC_APT_UPSTREAM``（默认 aliyun），**不来自请求参数**，所以不是开放代理；透传上游 4xx，上游不可达回 502（subiquity 随即换 mirror-selection 里的下一个候选）；支持 Range（206） |
| `xibmc/unattended.py` | ``mirror-selection.primary`` 第一候选改为**控制台自己的代理** ``<base_url>/apt/``（新增 ``_internal_apt_mirror``，``_apt_mirrors`` / ``_security_mirror`` 增加 ``base_url`` 入参）；公网镜像（aliyun / tencent / archive）留作兜底——控制台连不上外网时探测失败，subiquity 自动换下一个，不会比以前差；security 口袋默认跟随 primary 第一个（否则 ``updates: security`` 那步又要去拉够不着的源）。``extra_params.apt_mirrors`` / ``apt_security_mirror`` 仍可整体覆盖 |
| `data/pxe/unattended/{ubuntu-desktop-user-data,ubuntu-24.04-user-data,ubuntu-user-data,user-data}` | 4 份已落盘种子同步补上内部镜像（否则要等 UI 重新「写入 unattended 目录」才生效） |
| `tests/test_apt_mirror_proxy.py` | **新增 24 例**：路径白名单 / 穿越拒绝 / 上游来源、内部镜像打头且公网兜底、覆盖优先、渲染出的 user-data 两块都指向代理 |

### 验证

```bash
python -m pytest tests/ -q      # 705 passed, 1 skipped（原 681 + 新增 24）
# tests/test_apt_mirror_proxy.py（新增 24 例）：
#   白名单放行（含 by-hash 长路径）、.. 穿越与 etc/passwd 等一律 404、
#   上游只认配置/环境变量、代理打头+公网兜底、显式覆盖优先、
#   security 跟随 primary、渲染结果两块都指向 <base>/apt/
# 线上复核（http://192.168.142.1:8787/apt/）：
#   dists/noble/Release 200(255K)  dists/noble/InRelease 200
#   dists/noble-security/Release 200   dists/noble-updates/Release 200
#   pool/main/u/ubuntu-meta/ubuntu-desktop_1.539_amd64.deb 200（file 识别为 Debian package）
#   475MB 的 linux-firmware deb 流式下载正常；HEAD 200；Range 206
#   速率：主机直连 934KB/s vs 经代理 869KB/s —— 瓶颈在上游链路，不在本路由
```

### 现场待确认

重装一次桌面。桌面整包约 1.5GB，按当前上游带宽约 30 分钟，
**别把慢当成卡死**。若仍失败：

- 装机端：`/var/log/curtin/install.log` 看 apt 真实报错；
- 服务端：`curl -sI http://192.168.142.1:8787/apt/dists/noble/Release` 确认代理活着；
- 代理上游可换：控制台 PXE 配置里设 `pxe_local.apt_upstream`（或环境变量
  `XIBMC_APT_UPSTREAM`），指向内网更快的镜像后重启服务。

当时评估过的另外两条路（未采用，记录备查）：给 PXE 网段开 Windows NAT + 修 DHCP DNS；
或先把 `ubuntu-desktop` 从 packages 去掉、装成 server 后再补桌面。

---

## 本地安装源默认化 + 品牌标题刷新不变 修复（2026-11-10）

### 一、ISO 即本地安装源：默认解包，菜单指向解包树

``data/images`` 里的 ISO（含镜像库下载回来的）本身就是完整安装源。解包成目录树后，
引导菜单把 ``inst.repo`` 指向树，安装器按需读文件——不再把整块 ISO 拉进客户端内存
（4GB 的 CentOS-7 / Kylin 以前要 5GB+ 空闲内存才能装），多台机器也能并行装。

| 文件 | 改动 |
|---|---|
| `xibmc/pxe_local/iso_catalog.py` | 新增 ``tree_useful()`` / ``_auto_unpack_enabled()`` / ``maybe_auto_unpack()`` / ``register_downloaded()``；``scan_directory()`` 补录新文件后自动解包。开关：设置项 ``pxe_local.auto_unpack``（默认开，传 0/false/off 关） |
| `xibmc/imagelib.py` | 下载落盘后调 ``register_downloaded()``：登记 → 提取引导文件 → 自动解包，不用再手点一次「解包」 |
| `xibmc/pxe_local/service.py` | ``get_config()`` 暴露 ``auto_unpack``、``save_config()`` 接收它（PXE 配置页/接口可直接改） |
| `tests/test_auto_unpack.py` | **新增 30 例**：family 白名单（Windows/ESXi 跳过）、开关取值、已就绪跳过、解包失败不抛、下载链路顺序 |
| `tests/test_menu_image_versions.py` | fixture 补隔离解包根目录——本机真解包过的 ISO 会让菜单改指树，此前用例写死"指向 ISO"必然对不上（本次现场就踩到） |

**Windows（wimboot）与 ESXi（mboot）不解包**：它们的引导方式用不到树，解了只是白占
磁盘（Win10 6.5G / Server 5.2G）。

本次现场解包（``data/pxe/trees``，串行执行，解包是全局单任务的）：

| ISO | 文件数 | 体积 | 耗时 |
|---|---|---|---|
| CentOS-7-x86_64-DVD-1804 | 4019 | 4.16 GB | 31s |
| Kylin-Server-V10-SP3-2403 | 2970 | 4.36 GB | 41s |
| AlmaLinux-9-latest-x86_64-minimal | 1023 | 2.86 GB | 19s |

解包后菜单（``GET /pxe/menu.ipxe``）alma/kylin/centos 全部变成::

    inst.repo=http://<控制台>/pxe/tree/<ISO 名>/     ← 原来是 /media/iso/<ISO>

各树的 ``.treeinfo`` 与 ``repodata/repomd.xml``（Alma 在 ``Minimal/`` 下）经 HTTP
分发均 200。

### 二、改了品牌，刷新还是旧标题

**现象**：设置页改了标题/logo，左上角、标签标题、logo 都立刻变了，但每次刷新
页面还是先看到 ``x_ibmc 批量带外控制台``。

**定位**：``dist/index.html`` 里有两处**构建期烤死**的标题——``<title>`` 和启动
遮罩 ``<div class="title">``，都来自 ``.env`` 的 ``VITE_APP_TITLE``（由 vben 的
inject-app-loading 插件生成）。品牌是运行期配置（``/api/settings/ui``），
``initBrand()`` 只改 preferences，管不到这两个地方。遮罩 ``position:fixed;
z-index:9999`` 盖住全屏，看起来就是"改了不生效"。

浏览器实测确认运行期链路本身是好的（Playwright + Chrome）：左上角文字、logo、
标签标题、首页在应用挂载后都已是新值——只有遮罩和静态 ``<title>`` 是旧的。

**修法**：服务端在返回 SPA 入口时替换，改完即生效，**不用重新构建前端**。

| 文件 | 改动 |
|---|---|
| `xibmc/api/routes/system.py` | 新增 ``index_router``：``GET /`` 与 ``/index.html`` 读品牌标题，替换 ``<title>`` 与遮罩文字后返回（HTML 转义，防标题里带标签） |
| `xibmc/api/routes/__init__.py` | ``index_router`` 挂进根路径路由，且**必须早于** `app.py` 的 StaticFiles 挂载 |
| `tests/test_brand_ui.py` | **新增 5 例**：标题与遮罩双双替换、``/index.html`` 同样生效、未自定义回落默认值、HTML 转义、入口路由优先于静态挂载 |

### 验证

```bash
python -m pytest tests/ -q      # 764 passed, 1 skipped（原 729 + 30 + 5）
# 线上复核：
#   curl -s http://127.0.0.1:8787/ | grep -o '<title>[^<]*</title>'
#     → <title>自动化集成平台</title>        （遮罩文字同样替换）
#   PUT /api/pxe-local/config {"auto_unpack": false} → 配置页/接口可关
#   Playwright 首屏 HTML：title 与遮罩均为新标题；应用挂载后左上角/logo/首页均正常
```

---

## NFS 文件句柄跨重启失效导致 EIO / apt 退 100 修复（2026-11-10）

### 现场现象（两个，同一病根）

- **Ubuntu Server**：``subiquity/Install/install/configure_apt`` →
  ``curtin in-target -- apt-get update`` 返回 **100**，
  随后 ``bash: /etc/bash.bashrc: Input/output error``。
- **Ubuntu Desktop**：``curtin_install/run_curtin_step`` 到 curthooks 崩，
  ``exec /bin/bash`` 报 ``[Errno 5] Input/output error``。

共同点：**live 根（NFS 上的 squashfs）读不出来**，且服务端
``logs/nfs_rpc.log`` 里 ``NFS READ 失败`` **0 条**——读操作全部"成功"。

### 根因：句柄用进程内自增计数当 ino

``HandleMap.ino_for()`` 原来是 ``self._next += 1``。**服务一重启，计数归零**，
客户端缓存里的旧句柄全部落到**别的路径**上：

- 服务端按句柄找到"某个文件"，正常读出数据、回 NFS3_OK，**零报错**；
- 客户端那边拿到的是**错文件的内容** → squashfs 判定损坏 → EIO；
- ``apt-get update`` 读 /etc/apt 读到错内容 → 退 100；
- ``exec /bin/bash``、``bash: /etc/bash.bashrc`` 全是 EIO。

触发条件就是"重启服务时正好有机器在装机"——本次线上连着重启好几次
（改 apt 代理、改品牌、改自动解包），每次都把正在装的机器打中了。
旁证：``logs/nfs_rpc.log`` 里 194,025 次 read ≈ 把 149MB 的 squashfs
反复读了 41 遍（页缓存全废，因为数据对不上）。

### 修法

| 位置 | 改动 |
|---|---|
| `xibmc/pxe_local/nfsd.py` `HandleMap` | ino 改为**路径 blake2b 哈希**（确定性）：任意两次进程重启生成的句柄完全一致，客户端缓存的句柄继续有效。64 位碰撞时换盐重算，保证一条路径一个 ino |
| 同上 | 反向映射（ino → 路径）**落盘**到 ``data/pxe/nfs-handles.json``：新进程启动读回，客户端还没重新 LOOKUP 的旧句柄也认得出。20s 节流写盘 + ``stop()`` 强制落盘；损坏/超限（20 万条）都安全降级 |
| 同上 `NFSService._path_or_err()` | 新增统一入口：句柄格式对但认不出来 → **NFS3ERR_STALE**（Linux 客户端会丢弃 dentry 重新 LOOKUP，自愈），只有截断/魔法数不对才回 BADHANDLE。原先是 11 处裸 ``path_for_handle`` + BADHANDLE |
| 同上 `NFSService.__init__` | 新增 ``handle_persist_path`` 参数，由调用方注入（`service.py` 传真实路径）；不注入就不落盘，测试不会写进真实 data |
| `xibmc/pxe_local/service.py` | 启动 NFS 时传入 ``config.DATA_DIR/"pxe"/"nfs-handles.json"`` |
| `tests/test_nfs_handle_stability.py` | **新增 13 例**，含两个 RPC 级用例：真起 NFS 服务 → MOUNT/LOOKUP/READ → ``stop()`` → **再起一个实例模拟重启** → 用客户端缓存的旧句柄读，数据必须逐字节一致；以及认不出的句柄必须回 STALE 而不是静默读到别的文件 |

### 验证

```bash
python -m pytest tests/ -q      # 778 passed, 1 skipped（原 765 + 新增 13）
# tests/test_nfs_handle_stability.py：
#   test_old_handle_reads_same_data_after_restart   ← 完整复现并钉死线上病因
#   test_stale_handle_gets_stale_not_wrong_file
#   ino 确定性 / 落盘往返 / 损坏文件降级 / 无 persist 路径时 flush 是 noop
# 线上复核：测试跑完 data/pxe/nfs-handles.json 未被创建（注入式路径生效）
```

### 现场待确认

重新 PXE 装一台 Ubuntu（server / desktop 都行）。这次应该能过 curthooks 与
``configure_apt``。若还有问题，``logs/nfs_rpc.log`` 里现在能看到三类信息：
``NFS READ 失败``（真读失败，带 errno 与 NFS 状态码）、STALE 自愈、
以及句柄反向表的落盘情况。

---

## apt 代理加本地缓存：重启不再打断桌面装机（2026-11-10）

### 现场现象

桌面装机再次死在包下载这一步::

    subiquity/Install/install: Command [... 'system-install', '/target',
      ... '--download-only', '--', 'ubuntu-desktop'] returned non-zero exit status 100

### 根因：控制台重启把正在进行的 deb 下载连接掐断

`logs/xibmc_8787.log` 里的行号把因果焊死了：

- 客户端最后一条 apt 请求在**第 78580 行**，下一条日志就是**第 78596 行**
  ``Started server process [22240]``——我部署 NFS 句柄修复时重启了控制台；
- 更早一次：92 个 deb 下到**第 76009 行**，**第 76010 行**就是重启标记。

subiquity 的 ``install_package`` 会重试 3 次（间隔 1s/4s/7s），
而「停进程 → 起进程 → 应用启动」的停机窗口比这长，三次重试全落在窗口里
→ apt 连接被重置 → 退 100。**不是 apt 源的问题**：同一份代理此前成功
服务过 92 个 deb，上游 aliyun 也一直可达。

### 修法：pool/ 本地磁盘缓存

deb 是不可变内容，命中缓存后本地直接发——重启、断连、重试都不再打上游。

| 位置 | 改动 |
|---|---|
| `xibmc/api/routes/local_pxe.py` | ``GET/HEAD /apt/{path:path}`` 增加缓存短路：命中即 ``FileResponse`` 本地发（支持 Range / HEAD / ETag） |
| 同上 | 未命中时上游流式拉取**边下边写 .part**，完整拿到 200 才 ``os.replace`` 原子入库；客户端中途断开只留 .part，**半个 deb 永远不会被当成完整包发出** |
| 同上 | 只缓存 ``pool/``（不可变）；``dists/`` 索引会变，照旧回上游重新验证 |
| 同上 | 容量上限默认 16 GiB（设置项 ``pxe_local.apt_cache_max``，单位字节），超限按 mtime 从旧到新淘汰到 90%；缓存在 ``data/pxe/apt-cache/`` |
| `tests/test_apt_mirror_proxy.py` | **新增 9 例**：命中本地发 / Range 206 / HEAD / 0 字节残留不生效 / 只缓存 pool / 缓存路径保留目录结构 / 超限淘汰最旧 / 未超限不动 / .part 不提交 |

### 验证

```bash
python -m pytest tests/ -q      # 787 passed, 1 skipped（原 778 + 新增 9）
# 线上复核：
#   预置一个假 deb 进缓存 → GET 200 且内容逐字节正确、Range 206、HEAD 200
#   取一个未缓存的真 deb → 200 且落进 data/pxe/apt-cache/pool/main/u/ubuntu-meta/
#   再取同一个 → 200、5.8ms（纯本地，不打上游）
```

### 现场待确认

重新上电装桌面。这次包下载阶段即使控制台被重启，已下到的 deb 也从缓存发，
subiquity 重试能直接续上。**运维约定：装机期间不要重启控制台**——缓存能把
损失降到最低，但正在传输的那一个 deb 仍然会断。

---

## 确认框自动答 yes + 裸 autoinstall 兜底护栏（2026-11-10）

### 问题

"Continue with autoinstall? (yes|no)" 还要人回答吗？——**不用了**。

### 机制（源码级）

subiquity 客户端用 ``input()`` 从**标准输入**读答案，而它的 stdin 就是控制台
tty（agetty ``--skip-login`` 拉起来的）：::

    # subiquity/client/client.py  noninteractive_confirmation()
    answer = await run_in_thread(input)      # ← 从控制台 tty 读一行

所以**往控制台 tty 写 ``yes\n`` 就等于自动回车**。服务端这边则永远保证内核行里
有那个裸词，正常情况下根本不会问。

### 改了什么

| 位置 | 改动 |
|---|---|
| `xibmc/unattended.py` | ``_auto_confirm_script()``：新增自动确认兜底段，拼进 ``early-commands``（**与擦盘段合并在同一个 YAML 列表里**——``early-commands`` 是映射键，写两遍后者会覆盖前者）。开机后起一个后台进程：读 ``/dev/vcs*``（虚拟控制台当前屏幕）匹配 ``Continue with autoinstall``，**只在真的看到那个提示时**才往 ``/dev/tty1``、``/dev/console`` 写 ``yes``；不误答别的提示，也不会往 shell 打命令（那会执行 yes 命令刷屏）。串口控制台没有 vcs，按内核行里的 ``console=ttyS0`` 有限次喂。开关：``extra_params.auto_confirm``（默认 on） |
| `xibmc/unattended.py` | ``early-commands`` 重构成可分段组装：``_assemble_early_commands()`` / ``_confirm_only_block()`` / ``_indent_block()``；擦盘与自动确认各自可关，都关才不出这个键 |
| `xibmc/pxe_local/menu.py` | 新增 ``ensure_autoinstall_token()``：**兜底护栏**。裸 ``autoinstall`` 词丢了就补到内核行最前（URI 后第一个参数，行尾被截断也丢不了它）；``autoinstall=xxx`` 不算裸词，会先清掉再补 |
| `menu.py` / `menu_template.py` / `hierarchy.py` | 4 处 Ubuntu 内核行出口 + netbootxyz 层级菜单路径全部套上护栏 |
| `data/pxe/tftpboot/custom_multios_menu.ipxe` | **删除**（4131B）。全系统唯一把 ``autoinstall`` 写在 ``---`` 之后的文件，11 月 2 日的残留、引用 22.04 老 ISO、零引用——确认框的真正来源 |
| `data/pxe/unattended/` 4 份 Ubuntu 种子 | 同步插入自动确认段（种子是静态文件，不等 UI 重新保存） |
| `tests/test_wipe_disks.py` | 更新多段断言 + **新增 5 例**：默认开启、各关法、可独立成段、都关即无、串口分支 |
| `tests/test_apt_mirror_proxy.py` | **新增 5 例**：``ensure_autoinstall_token`` 的保留/补头/``=`` 形式不算/空值/不重复 |

### 验证

```bash
python -m pytest tests/ -q      # 802 passed, 1 skipped（原 787 + 新增 15）
# 四种开关组合渲染结果：
#   默认        → early-commands 2 段 [擦盘, 自动确认]
#   只关确认    → 1 段 [擦盘]
#   只关擦盘    → 1 段 [自动确认]
#   都关        → 无 early-commands
# 4 份落盘种子均 YAML OK 且含两段；菜单两条 Ubuntu 内核行 autoinstall 均打头
```

### 现场待确认

重新上电装桌面/server。正常情况**不会再弹确认框**（菜单保证裸词在位）；
万一某条路径又把词弄丢了，兜底段会自动答 yes，装机继续往下走。

---

## 各级菜单引导项与对应 ISO 绑定修复 · 桌面无人值守改绑桌面 ISO（2026-11-12）

### 现象

菜单选「Ubuntu Desktop (autoinstall)」，客户端实际引导/解包的是
**live-server** 的文件：内核取 `images/ubuntu-24.04`（服务器 ISO 的内核）、
NFS 根挂 `ubuntu-24.04-live-server-amd64` 树，桌面 ISO（已解包在
`data/pxe/trees/ubuntu-24.04-desktop-amd64`）反而没人用。

### 根因

`menu._pick_live_server_iso` 对桌面 key **优先挑非桌面 ISO**，再把内核/initrd
切到服务器镜像目录（`boot_key`  hack）。两条渲染路径（`default_menu` 与
`menu_template._build_entry_lines`，后者还覆盖 per-client 直启）都走这套逻辑，
于是"选了桌面、装了服务器"。

### 改了什么

| 位置 | 改动 |
|---|---|
| `xibmc/pxe_local/menu.py` | Ubuntu 分支改绑 `_guess_iso(key, isos)`：桌面条目拿桌面 ISO、服务器条目拿 live-server ISO；删除 `boot_key` 内核切换 hack，内核/initrd 固定取本条目镜像目录；NFS 树按绑定 ISO 取 |
| `xibmc/pxe_local/menu.py` | 删除 `_pick_live_server_iso`（ embodies 错误策略，留着迟早被再接回去）；自建 `*-casper.iso` 的排除逻辑并入 `_guess_iso` 候选过滤 |
| `xibmc/pxe_local/menu_template.py` | `_build_entry_lines` 同步改绑 `_guess_iso(os_key, iso_names) or iso_filename`，删除内核切换；模板菜单 / 构建器预览 / per-client 直启三条出口一并修复 |
| `xibmc/unattended.py` | 桌面 `source.id` 默认 **ubuntu-desktop**（桌面 ISO 的 install-sources.yaml 里就有这个源，桌面随 squashfs 装、不外网拉）；`packages` 只留附加包（openssh-server/curl/wget/vim），不再列 ubuntu-desktop 元包；`extra_params.source_id` / `desktop_source_id` 仍可覆盖 |
| `data/pxe/unattended/{user-data,ubuntu-24.04-user-data,ubuntu-user-data,ubuntu-desktop-user-data}` + `data/unattended/` 同名副本 | 按新生成器重新生成（改前备份在 `backup_unattended_pre_desktop_fix/`） |
| `tests/test_boot_menu_multi_os.py` | 桌面条目断言改为"绑桌面 ISO + 桌面内核 + 桌面解包树"，新增 NFS 树绑定与服务器条目回归两例；桌面 autoinstall 断言改为 `source.id=ubuntu-desktop`、无元包；新增 live-server 回退场景（source_id + packages 覆盖） |
| `tests/test_ubuntu_live_source.py` 等 5 个文件 | 挑选逻辑测试从 `_pick_live_server_iso` 迁移到 `_guess_iso`（官方包优先/禁自建 casper 包/桌面服务器分流/最高版本/无匹配返回空） |

### 验证

```bash
python -m pytest tests/ -q      # 821 passed, 1 skipped；3 failed 为本机缺
                                # 192.168.1.x 网卡导致的环境性失败
                                # （test_apt_mirror_proxy 的 IP 回退，与本次无关）
# 真实数据端到端渲染（data/images 全量 ISO + exportable_trees）：
#   :install-ubuntu-desktop      → images/ubuntu-desktop 内核 +
#        nfsroot=…:/ubuntu-24.04-desktop-amd64 +
#        ds=nocloud-net;s=…/ubuntu-desktop-user-data/
#   :install-ubuntu-desktop-2404 → images/ubuntu-desktop-24.04，同上
#   :install-ubuntu / -2404      → images/ubuntu(-24.04) 内核 +
#        nfsroot=…:/ubuntu-24.04-live-server-amd64（不受影响）
# 桌面种子 YAML：source.id=ubuntu-desktop，packages=[openssh-server,curl,wget,vim]
```

### 现场待确认

1. **内存**：桌面 ISO 的 GNOME live 会话 + snapd 预置种子比服务器版重，
   4GB 是下限、**8GB 才稳**（不够时 snapd/sysstat 起不来、内核 hung task，
   屏幕停在 cloud-init）。菜单里已有 `NEED-RAM>=4GB` 提示。
2. 桌面 ISO 的 `ubuntu-desktop` 源是 `fsimage-layered`（minimal.squashfs +
   minimal.standard.squashfs），NFS 根上 curtin 抽取若报
   "An error occurred. Press enter to start a shell"，把机器档案的
   `extra_params.source_id` 改成 `ubuntu-desktop-minimal` 再试。
3. 现场只有 live-server ISO（没导入桌面 ISO）时，桌面条目 `_guess_iso`
   返回空 → 菜单退回 `url=` 缺失时不挂 url；此时按回退方案在档案里显式给
   `source_id: ubuntu-server-minimal` + `packages: [ubuntu-desktop, …]`
   走 apt 装桌面（需 apt 镜像可达）。

---

## 桌面条目改绑 live-server ISO · 无人值守桌面方案 A 落地（2026-11-12）

### 现场取证（改之前的最后一次尝试）

把桌面条目绑定到**桌面 ISO 解包树**后实测失败，服务端拿到三组硬数据：

| 证据 | 数值 | 结论 |
|---|---|---|
| 虚拟机配置（vmx） | `memsize=10088`（10GB）、2 vCPU | **排除内存不足**——不是 4GB 机器的问题 |
| VMware 控制台双截图（15:00 / 15:03，vmrun 被禁后用 PowerShell 抓窗口） | **逐像素相同**，停在 `NetworkManager-wait-online` / `cups` 阶段，满屏 `[DEPEND]` | 引导实质停摆，不是"慢" |
| NFS 服务端日志（47 万行） | 48.5 万次 read、**0 错误**、全部应答；吞吐约 15–40 读/秒，一度 28 分钟零请求 | 服务端没丢包，是客户端 I/O 被饿死 |

内核侧：`sadc` / `cron` / `snapd` / `systemd-udevd` 全部 D 状态 blocked 122s→491s，`snapd.service` 反复重启——与 2026-11-09 的取证结论一致，但那次怀疑内存，这次 10GB 照样卡，**确认与内存无关**。

### 根因（定论）

桌面 ISO 的 live 会话开机时 snapd 要把约 **1GB 预置 snap**（firefox / gnome-42-2204 / core22 / thunderbird / snap-store / ubuntu-desktop-bootstrap …）种完才能起来；NFS 根下每次读块都走网络，Python 用户态 NFS 服务器吞吐只有几 MB/s，客户端被饿死。**桌面 ISO + NFS 这条路本身走不动**，与配置正确与否无关（当时的绑定、内核同源、无人值守脚本全部正确）。

### 改了什么（方案 A：live-server ISO + apt 装桌面）

| 位置 | 改动 |
|---|---|
| `xibmc/pxe_local/menu.py` | 新增 `_ubuntu_live_iso()`：Ubuntu 条目挑 live ISO，**桌面条目优先 live-server ISO**（没有才退回桌面 ISO），服务器条目只用服务器 ISO（桌面 ISO 的默认源是 ubuntu-desktop-minimal，拿它装服务器会装出桌面系统）；自建 `*-casper.iso` 继续排除。新增 `_server_image_key_for()`：桌面条目换 server ISO 后内核/initrd **同源切到服务器镜像目录**（优先 `ubuntu-24.04`，退回旧布局 `ubuntu`，都没就绪则保持原 key） |
| `xibmc/pxe_local/menu_template.py` | `_build_entry_lines` 同步：`_ubuntu_live_iso` + 同源内核切换（模板菜单 / 构建器预览 / per-client 直启三条出口一并覆盖） |
| `xibmc/unattended.py` | 桌面分支回到 **live-server 语义**：`source.id` 默认 `ubuntu-server-minimal`（服务器 ISO 上没有 ubuntu-desktop 这个源，写了直接报错），`packages` 恢复 `ubuntu-desktop` 元包 + 少量工具；apt 第一候选仍是控制台 `/apt/` 代理 |
| `data/pxe/unattended/ubuntu-desktop-user-data` + `data/unattended/` 同名副本 | 按新生成器重新生成（改前备份 `backup_unattended_pre_planA/`） |
| `tests/test_ubuntu_live_source.py` | 挑选逻辑测试迁到 `_ubuntu_live_iso`，新增 6 例：桌面优先 server、服务器条目拒桌面 ISO、无 server 时退回桌面、禁 casper 自建包、最高版本、内核目录同源切换 |
| `tests/test_boot_menu_multi_os.py` / `test_autoinstall_cmdline_order.py` | 桌面条目断言改为"live-server ISO + 服务器内核目录 + live-server 解包树"；保留"只有桌面 ISO 时退回"用例 |

### 验证

```bash
python -m pytest tests/ -q      # 827 passed, 1 skipped；3 failed 为本机缺
                                # 192.168.1.x 网卡的环境性失败（与本次无关）
# 真实数据端到端渲染（data/images 全量 ISO + exportable_trees）：
#   :install-ubuntu-desktop      → images/ubuntu-24.04 内核 +
#        nfsroot=…:/ubuntu-24.04-live-server-amd64 + ubuntu-desktop-user-data
#   :install-ubuntu-desktop-2404 → 同上（版本化目录）
#   :install-ubuntu / -2404      → 不变，仍走 live-server
# 桌面种子 YAML：source.id=ubuntu-server-minimal，
#   packages=[ubuntu-desktop, openssh-server, curl, wget, vim]
# 离线可行性：控制台 /apt/ 代理缓存 643 个 deb（1.7GB），
#   ubuntu-desktop_1.539_amd64.deb 实测 200
```

### 现场待确认

重新引导该虚拟机：live 会话应秒级起来（server ISO 只预置 subiquity+snapd 约 100MB），
随后进入 subiquity，apt 阶段从控制台代理拉 ubuntu-desktop（约 2GB，内网比外网快）。
若 apt 阶段卡住，检查 `/apt/` 代理连通性与 `data/pxe/apt-cache` 命中率。

### 遗留观察（未改，非本次范围）

菜单里 `echo Loading ... (NFS 解包树 ...)` 与 Windows 旧布局告警行含中文，
iPXE 控制台（CP437）会显示乱码——`menu.find_non_ascii_display_lines` 能检出，
属既有问题，需要时统一改成 ASCII。

---

## 修复重启卡 `[FAILED] Failed unmounting cdrom.mount`（2026-11-12）

### 现象

live-server 无人值守装机成功后重启，systemd 卡在
``[FAILED] Failed unmounting cdrom.mount - /cdrom``—— casper 的 live 环境把
安装介质挂在 ``/cdrom``，这个挂载项被带进目标系统的 ``/etc/fstab``；装机后的
机器没有光驱/介质，systemd 每次关机/重启尝试卸载必然失败，每个单元卡满 90 秒
超时才继续（批量装机重启集体变慢，还伴随一串 `[FAILED]` 刷屏）。

### 改了什么

| 位置 | 改动 |
|---|---|
| `xibmc/unattended.py` | 新增 `_cdrom_fstab_cleanup_command()`，拼进 autoinstall 的 `late-commands`：`curtin in-target -- sh -c "grep -v '[[:space:]]/cdrom[[:space:]]' /etc/fstab > /etc/fstab.tmp && mv /etc/fstab.tmp /etc/fstab" || true`。按**挂载点字段**匹配，只删 `/cdrom` 行，不影响根分区/数据盘；没有该行时是空操作；`|| true` 保证任何情况不中断安装 |
| `data/pxe/unattended/{user-data,ubuntu-24.04-user-data,ubuntu-user-data,ubuntu-desktop-user-data}` + `data/unattended/` 同名副本 | 按新生成器重新生成（改前备份 `backup_unattended_pre_cdrom_fix/`）；late-commands 3 → 4 条 |
| `tests/test_ubuntu_install_finish.py` | 新增 1 例：断言清理命令存在、走 in-target、匹配挂载点字段、`|| true` 收尾 |
| `tests/test_wipe_disks.py` | late-commands 条数断言 3 → 4 |

### 验证

```bash
python -m pytest tests/ -q      # 827 passed, 1 skipped（3 个失败为本机缺
                                # 192.168.1.x 网卡的环境问题，与本次无关）
# grep 行为实测：
#   含 /cdrom 行的 fstab → 该行被删，其余行原样保留
#   不含 /cdrom 行的 fstab → 原样输出（空操作）
# 4 份落盘种子均 YAML OK 且含该清理命令
```

### 现场待确认

已装机的机器（补丁下发前装的）手动执行一次即可，不必重装：

```bash
sudo sed -i '/[[:space:]]\/cdrom[[:space:]]/d' /etc/fstab
cat /etc/fstab        # 确认没有 /cdrom 行
```

---

## 修复装机完成后关机卡死 `cdrom.mount`（2026-11-12）

### 现象

live-server 无人值守装机成功后重启，屏幕停在
``[FAILED] Failed unmounting cdrom.mount - /cdrom.`` 再不往下走。
服务端取证：客户机 CPU 归零（5 秒 0.02s）、VMware Tools 心跳 15:50:01
超时、NFS 日志 15:49:37 后零请求、屏幕 5 分钟不变——**live 环境的关机
流程挂死，机器永远不重启**，每次装机完都要人工 reset。

### 根因（三层）

1. casper 把 NFS 解包树挂在 ``/cdrom``，live 环境关机时要卸载它；
2. 本项目用户态 NFS 服务器的 MOUNT **UMNT(proc 2) 返回了空回复**，
   客户端 XDR 解不出状态字，umount 直接失败；
3. 卸载失败后整个关机流程卡死（不是等 90 秒超时，是再也不动）。

### 改了什么

| 位置 | 改动 |
|---|---|
| `xibmc/pxe_local/nfsd.py` | MOUNT UMNT(proc 2) 返回合规的 ``NFS3_OK`` 状态字（原来返回空串） |
| `xibmc/unattended.py` | late-commands 新增 **live 环境** ``systemctl mask cdrom.mount || true``（不带 in-target）：/cdrom 照常挂、安装器照常用，关机时 systemd 不再尝试卸载——NFS 只读导出，重启自然断开 |
| `xibmc/unattended.py` | 新增强制重启兜底 ``nohup sh -c "sleep 90; reboot -f" >/dev/null 2>&1 &``：正常关机杀进程阶段会把它带走（不开火），只有关机卡死时才开火，保证机器一定重启进目标系统。开关 ``extra_params.reboot_watchdog``（默认 on） |
| `data/pxe/unattended/` 4 份 Ubuntu 种子 + `data/unattended/` 副本 | 重新生成，late-commands 5 → 6 条；备份 `backup_unattended_pre_shutdown_fix/` |
| `tests/test_ubuntu_install_finish.py` | 新增 2 例：live 环境 mask cdrom.mount（不得带 in-target）、重启兜底默认开且可关 |
| `tests/test_wipe_disks.py` | late-commands 条数断言 5 → 6 |

### 验证

```bash
python -m pytest tests/ -q -p no:randomly   # 829 passed, 1 skipped
                                           # 3 failed 为本机缺 192.168.1.x 网卡的环境问题
# 注：默认随机顺序下 test_nfsd::test_status_and_stats 偶发失败——
#      Windows SO_REUSEADDR 允许两进程绑同一端口（见 sockutil.py 注释），
#      随机顺序下前一个测试泄漏的 NFS 实例抢占端口导致 stats=0。
#      既有隔离问题，与本次改动无关（固定顺序即全绿）。
# late-commands 实测 6 条：回呼 / 禁自动更新 / 目标 fstab 清 cdrom /
#   live 环境 mask cdrom.mount / 重启兜底 / install.log
# 4 份落盘种子均 YAML OK 且含全部 6 条
```

### 现场待确认

1. **已卡死的机器**：VMware 工具栏 → 电源 → 重启客户机（reset）。重启后会
   重新 PXE 引导进菜单，30 秒默认项是"本地引导"，装好的系统从本地盘起来；
   想跳过菜单可在 VM 的 BIOS/EFI 里把硬盘调到第一启动项。
2. 重装一台验证：装机完成后应自动重启进目标系统，不再需要人工 reset。
3. 看门狗开火时是**硬重启**（跳过关机流程）：机器停在关机画面超过 90 秒
   就会被强拉重启，属于预期行为；要守着控制台看干净关机就在机器档案里加
   ``extra_params.reboot_watchdog: off``。

---

## 桌面装机 exit 100 根因与修复（2026-11-12，SSH 远程取证）

### 取证方式

装机失败后 SSH 进目标机（admin1@192.168.142.188），读
`/var/crash/*.install_fail.crash`（2.5MB，含完整 subiquity/curtin 日志）、
apt history、并在真机上复现探测。

### 根因一：mirror 只写进临时 overlay，/target 的源始终是 file:/cdrom

崩溃报告铁证：

    17:15:55 Handling apt to target /tmp/tmpvhnplxkp/mount   ← 探测用的临时 overlay
    17:15:57 chroot /tmp/.../mount apt-get update → Get:1 file:/cdrom
    17:17:13 chroot /target apt-get update          → 还是 file:/cdrom
    17:18:58 apt-get install --download-only ubuntu-desktop
             → E: Unable to locate package ubuntu-desktop
             → returned non-zero exit status 100 → 掉 shell

netboot=NFS 环境下 subiquity 的 ``apt.mirror-selection`` 只写进探测用的
临时 overlay，**没有写进真正的 /target**；目标系统 apt 源始终是
``file:/cdrom``（live-server ISO），而 ubuntu-desktop 不在 ISO 里。

### 根因二：24.04 的 firefox 是 snap 过渡包

按根因一把桌面挪到 late-commands 后，真机实测又撞第二个坑：

    ==> Installing the firefox snap
    ==> Checking connectivity with the snap store
    error: cannot perform the following tasks:
    - Run configure hook of "firefox" snap ... mkdir: Permission denied
    - Run install hook of "mesa-2604" snap ... mkdir: Permission denied

``firefox`` 在 24.04 是 ``Pre-Depends: snapd`` 的 snap 过渡包，且属于
ubuntu-desktop 的 **Recommends**；内网连不上 snap store、snap hook 又
Permission denied → dpkg 退 1、整个 apt 事务中断。

实测对比（真机 ``apt-get install -s``）：带 recommends 660 个包且拉入
firefox；``--no-install-recommends`` 173 个包、**不装 firefox**，gdm3 /
gnome-shell / 各扩展全在。

### 改了什么

| 位置 | 改动 |
|---|---|
| `xibmc/unattended.py` | ``packages`` **去掉 ubuntu-desktop 元包**（只留 openssh-server/curl/wget/vim）——根因一 |
| `xibmc/unattended.py` | 新增 late-command：写显式代理源 + ``apt-get install -y --no-install-recommends ubuntu-desktop``（``_desktop_install_command``）。在全部装机步骤之后跑，自己写源自己装，不依赖 subiquity 的 mirror 机制；``--no-install-recommends`` 绕开 snap 版 firefox——根因二 |
| 4 份落盘种子 + `data/unattended/` 副本 | 重新生成；桌面 late-commands 6→7 条 |
| `tests/test_ubuntu_install_finish.py` | 新增 2 例：桌面包不在 packages、桌面安装命令含 in-target/代理源/`--no-install-recommends`；服务器版无桌面步骤 |
| `tests/test_boot_menu_multi_os.py` | 桌面断言从"packages 含元包"改为"late-commands 显式安装" |

### 验证

```bash
python -m pytest tests/ -q -p no:randomly   # 835 passed, 1 skipped
# 真机 SSH 实测（admin1@192.168.142.188）：
#   apt-cache policy ubuntu-desktop → Candidate 1.539（代理 noble/main）✓
#   apt-get install -s 对比：默认 660 包含 firefox(snap)；
#     --no-install-recommends 173 包、无 firefox、gdm3/gnome-shell 在 ✓
#   apt-get update（仅代理源）→ 27.9MB 拉取成功 ✓
# 注：在 live 的 /cow（4.8G）上真装会爆盘——真实装机装进 /target（100G）无此问题
```

### 现场待确认

1. 重装一台桌面验证：装机应走到 late-commands 的桌面安装（约 173 包 / 1.5GB，
   经控制台代理），装完自动重启进 GNOME 登录页；
2. 桌面装完后没有浏览器（firefox 被禁）。需要的话在机器档案
   ``extra_params.packages`` 里加纯 deb 浏览器，或另配内网 snap 代理；
3. 之前那台机器的 /cow 已 84% 满（live 环境跑过 apt），仅影响 live 会话，
   不影响已装系统；重新引导即可恢复。

---

## IBMC 装机（虚拟光驱）装 Ubuntu Server 完停在 cdrom 卸载失败（2026-11-13）

### 现象

用「服务器配置 → 批量操作 → IBMC 装机」挂镜像库 ISO、一次性光驱引导装
Ubuntu Server，装完重启时屏幕停在：

```
[FAILED] Failed unmounting cdrom.mount - /cdrom
[ 1421.554342] workqueue: drm_fb_helper_damage_work [drm_kms_helper]
                hogged CPU for >10000us 8 times, consider switching to WQ_UNBOUND
```

### 定位

1. **第一条不是目标系统的报错，是 casper live 安装环境关机时的报错**：
   ISO 还挂在 iBMC 虚拟媒体上，live 环境卸载 ``/cdrom`` 必然失败，随后
   initramfs 停在 ``Please remove the installation medium, then press
   ENTER`` 等键盘——带外机器没有键盘，**整个重启流程卡死**（与
   ``backup_unattended_pre_cdrom_fix`` 那次 PXE 现场同一根因）。
   VMware/Hyper-V 装 Ubuntu Server 是同类现象，人工拔盘 + 回车即可过去。
2. 无人值守链路的三道治理（``_live_env_cdrom_mask_command`` /
   ``_cdrom_fstab_cleanup_command`` / ``_reboot_watchdog_block``）都挂在
   **autoinstall 的 late-commands** 里，而虚拟光驱这条路根本不注入
   user-data（``_op_provision`` 的 cd 分支只记录 boot_parameter），
   所以一道都没生效。
3. **第二条是内核 WARNING 不是错误**：某个工作队列项在绑定 CPU 的 worker
   上单次跑了 >10ms（>10000us）8 次，内核建议改用 ``WQ_UNBOUND``。
   服务器上多为 ``drm_kms_helper`` / ``ast``（BMC 自带 ASPEED 显卡，
   接着 KVM 时尤其明显），不影响装机结果，可按需用
   ``video=astdrmfb:off`` 或不接远程控制台消掉。

### 改了什么

| 位置 | 改动 |
|---|---|
| `web-xibmc/src/views/xibmc/servers/install-modal.vue` | 新增「装完自动卸载 ISO 并重启」开关（默认开）+「卸载等待（分钟）」（默认 30），提交时下发 ``auto_cleanup`` / ``cleanup_delay``；Alert 说明 casper 卡死与自动脱控原理，提示等待时间要大于实际装机耗时 |
| `xibmc/orchestrator.py` | 装机预校验的 ISO 目录改用 ``pxe_svc.iso_dir()``（镜像库目录可在配置页改，原来写死 ``config.ISO_DIR`` 会误判"镜像不存在"）；修 ``_op_provision`` 闭包内外层 ``iso_name`` 重名导致的 ``UnboundLocalError``——该 bug 会让**所有** iso_name 装机直接失败 |
| `web-xibmc/src/views/xibmc/servers/index.vue` | 新增「装机状态」列（按 bmc_id 取任务 ``result.per_bmc``：进行中 / 已挂载 ISO / 安装中 / 已完成 / 失败 / 已停止，悬浮显示 ISO 地址、引导方式、电源动作、失败原因） |

后端 ``BatchProvision`` 本来就有 ``auto_cleanup`` / ``cleanup_delay``
（``_op_provision`` 阶段 5：sleep 到点后 ``unmount_media`` →
``set_boot("hdd")`` → ``set_power("reset")``），只是前端没暴露——
到点强制 reset 正好把卡在 ENTER 提示上的机器带进已装好的系统。

### 验证

```bash
# 批量装机接口透传 + 可中止
POST /api/provision {"bmc_ids":[...],"iso_name":"AlmaLinux-9-...iso",
                     "auto_cleanup":true,"cleanup_delay":300}
  → task.params.auto_cleanup=true / cleanup_delay=300 ✓
POST /api/tasks/<id>/stop → status=stopped ✓
# 无 auto_cleanup 的正常链路（mock BMC 实测）
POST /api/provision {...} → status=success,
  per_bmc.phase=installing, power_action=on, iso_url 按 BMC 网段选源 IP ✓
python -m pytest tests/ -q   # 833 passed, 1 skipped
```

### 现场待确认

1. 真机装一台 Ubuntu Server：确认到点自动卸载 + reset 后直接进目标系统，
   不再需要人工拔盘/回车；若装机耗时超过设定值，把「卸载等待」调大；
2. 若**已装好的目标系统**每次关机仍报同一句，说明 ``/cdrom`` 被带进了目标
   系统 fstab，登录后 ``grep -v '[[:space:]]/cdrom[[:space:]]' /etc/fstab``
   清掉即可——无人值守（PXE）链路已由 ``_cdrom_fstab_cleanup_command``
   自动处理，虚拟光驱交互装机需手工处理这一次；
3. ``drm_fb_helper_damage_work`` 刷屏属于 BMC 显卡驱动警告，确认不影响业务
   后可忽略，或用内核参数 ``video=astdrmfb:off`` 关闭。

---

## 图形装机菜单：iPXE 文本菜单 → GRUB 主题菜单（2026-11-13）

### 需求与结论

现场反馈"我的项目安装只有命令行页面，其他 PXE 都有每种系统的安装页面"。
对照 <https://yunfwe.github.io/2018/06/03/2018/一步步搭建PXE网络装机/> 定位：

- 文章的菜单是 **syslinux `vesamenu.c32` + `splash.jpg`**（`pxelinux.cfg/default`
  里 `default vesamenu.c32` / `menu background` / `menu color` / 每个系统一个
  `label`，默认 `localboot`）——**会画图形的是 pxelinux，不是 iPXE**；
- 本项目所有客户端都由 iPXE 引导（`bootfiles.ARCH_BOOT_FILES`），菜单是程序
  生成的 `menu.ipxe`。**iPXE 的菜单只有文本**（`menu` + `item`，无背景图/配色/
  图标），所以看起来就是"命令行页面"；
- 但每种系统的条目本来就有（实测 `GET /api/pxe-local/menu`：Ubuntu Server/
  Desktop ×2、AlmaLinux 9、CentOS/RHEL、CentOS 7、Kylin、openEuler ×3、
  ESXi 7.0、Windows ×3，按家族分组、30s 超时、默认本地盘）；
- 内核/initrd 全走 HTTP（`/pxe/images/...`）是项目刻意选的（TFTP 传大文件慢），
  换成 pxelinux 只能走 TFTP，会把装机速度打回去。

因此选 **GRUB 图形菜单**（UEFI）：GRUB 自带 `gfxterm` + `background_image` +
`png` 模块，内核/initrd 仍走 HTTP，速度不变。

### 改了什么

| 位置 | 改动 |
|---|---|
| `xibmc/pxe_local/grubcfg.py` | `render(..., theme=True)`：`terminal_output gfxterm` + `insmod png` + `background_image` + `menu_color_normal/highlight` + `timeout_style=menu`；条目与文本模式同源。新增 `write_assets()` 生成背景图 |
| `xibmc/pxe_local/splash.py`（新） | 纯 Python（zlib）生成 800x600 PNG 背景图：深蓝渐变 + 品牌色条，无第三方依赖（项目不引 Pillow） |
| `xibmc/pxe_local/bootfiles.py` | efi64 增加 `grubnetx64.efi` 下载项（Debian `grub-efi-amd64-signed` 的 **netboot 镜像**，实测内置 http/gfxterm/png/background_image 模块）；下载器支持 `deb_member`——纯标准库（ar + tar + lzma）从 `.deb` 里取成员；下载接口支持按 `name` 指定文件 |
| `xibmc/pxe_local/service.py` | 新设置 `pxe_local.menu_loader`（`ipxe` 默认 / `grub`）；`_boot_files()` 在 grub 样式下把 efi64 改发 `grubnetx64.efi`（没下载到该文件则保持 iPXE，绝不指向不存在的文件）；服务启动时自动生成图形 grub.cfg + 背景图 |
| `xibmc/api/routes/local_pxe.py` | `GET/PUT /pxe-local/menu-loader`（切换样式并即时刷新 DHCP 下发表）；`POST /pxe-local/grub-menu/generate` 支持 `theme` 并连同背景图一起写 |
| `web-xibmc/.../pxe/menu/index.vue` | 新增「图形装机菜单（GRUB）」卡片：样式切换（iPXE 文本 / GRUB 图形）、背景图预览、grub.cfg 预览、就绪状态与下载提示 |
| `xibmc/pxe_local/menu.py` | 顺手修掉真实 bug：iPXE 菜单条目名超过 25 字符时与标签粘连（`install-ubuntu-desktop-2404Ubuntu ...`），iPXE 会解析出错误条目名；改为按最长条目名动态对齐 |
| `tests/test_grub_graphical_menu.py`（新） | 7 例：主题指令、文本模式不回退、PNG 合法性、GRUB 就绪判定、下载项声明、`.deb` 成员提取、loader→DHCP 下发表联动 |

### 现场使用

1. PXE 服务 → 引导文件 → UEFI x64 → 下载 `grubnetx64.efi`；
2. 启动菜单 → 图形装机菜单 → 选「GRUB 图形」→「生成图形菜单」；
3. UEFI x64 客户端下次引导即看到：背景图 + 每种系统一个条目 + 默认
   「Boot from local disk」+ 30 秒回本地盘。

### 限制（已与现场确认）

- **BIOS 客户端没有 GRUB 镜像**，仍显示 iPXE 文本菜单；要 BIOS 也图形化需另上
  syslinux vesamenu（代价：内核/initrd 只能走 TFTP）；
- `grubnetx64.efi` 由 Debian 签名，Secure Boot 打开且不信任 Debian 证书时
  起不来——与项目现有未签名 iPXE 固件的前提一致（装机环境通常关 Secure Boot）；
- 背景图用 TFTP 相对名寻址（GRUB 经 TFTP 加载时 root 就是 TFTP 根）。

---

## 启动菜单自动装机 + 安装器图形页面 + 预启动环境（RAID 维护）（2026-11-13）

### 现场需求

1. "安装器默认加载自己系统的安装页面，而不是全部都是命令行页面，PXE 无人值守脚本
   实现自动化即可"；
2. "现在的启动菜单无法实现自动安装"；
3. "启动菜单的镜像选择全部使用解包，解包功能在镜像库中实现"；
4. "制作一个 linux 预启动映像，用于预启动环境远程配置 RAID"。

### 定位

- **命令行安装页的根因**：``RHEL_KICKSTART_TEMPLATE`` 写死了 ``text`` +
  ``skipx``，anaconda 被摁在文本安装页；改为可配置的 ``${installer_ui_cmd}``
  （默认 ``graphical``，``extra_params.installer_ui=text`` 可退回串口/无显示环境），
  并用 ``tools_pxe/seed_answer_files.py --force`` 重生成 12 份应答种子。
- **不能自动装机**：默认菜单是 ``set default local`` + 30 秒超时——没人选条目就回
  本地盘，自然不会装。改为默认项可配：``pxe_local.menu_default``
  （``install`` 默认 = 超时直接开装第一个安装条目；``local`` = 旧行为）。
- **全部解包**：菜单条目本来就只引用解包产物——``inst.repo=/pxe/tree/<ISO>/``
  （整盘解包树）、内核/initrd 取 ``/pxe/images/<key>/``（同一棵树里提取），
  没有 ``/media/iso/`` 回退；镜像库补「全部解包」一键把未解包 ISO 全送进队列。
- **预启动映像**：选型后采用 SystemRescue（官方 PXE 参数
  ``archisobasedir=sysresccd ip=dhcp archiso_http_srv=...``），ISO 导入镜像库 +
  整盘解包即成 PE，无需自制镜像。

### 改了什么

| 位置 | 改动 |
|---|---|
| `xibmc/unattended.py` | kickstart 去掉 ``text``/``skipx``，改 ``${installer_ui_cmd}``（默认 graphical） |
| `tools_pxe/seed_answer_files.py` | 已用 ``--force`` 重生成 12 份应答文件（现含 ``graphical``） |
| `xibmc/pxe_local/menu.py` | ``default_menu(default=...)``：默认项回填（install=第一个安装条目 / local）；修掉条目名 >25 字符与标签粘连导致 iPXE 解析错条目名的 bug；PE 条目改接 SystemRescue 解包树 |
| `xibmc/pxe_local/service.py` | 新设置 ``pxe_local.menu_default``（install/local）、``pxe_local.pe_rootpass``；``save_config`` 白名单 + 取值校验 |
| `xibmc/pxe_local/preboot.py`（新） | PE 模块：找 SystemRescue 解包树、生成引导参数（rootpass + nofirewall + archiso_http_srv）、iPXE 条目、RAID 工具助手脚本 |
| `xibmc/api/routes/local_pxe.py` | `GET/PUT /pxe-local/preboot`（状态/root 口令）、`GET /pxe/pe/raid-tools.sh` |
| `web-xibmc/.../pxe/menu/index.vue` | 「图形装机菜单」卡片旁新增「预启动环境（PE · 远程配置 RAID）」卡片：就绪状态、root 口令、SSH 步骤、引导参数；iPXE 菜单卡增加「菜单默认项：自动装机 / 本地盘」切换 |
| `web-xibmc/.../images/index.vue` | 镜像库工具条新增「全部解包」 |
| `tests/test_preboot_env.py`（新） | 7 例：PE 状态/引导参数、item 标签必须 ASCII、RAID 脚本、菜单默认项两种取值、条目名不再粘连 |

### 现场使用（远程配 RAID）

1. 镜像库：SystemRescue ISO 已下载并整盘解包（`systemrescue-13.03-amd64`，419 文件 / 1.33GB）；
2. 启动菜单 → 预启动环境：确认就绪、按需改 root 口令（默认 `xibmc`）；
3. 机器 PXE 引导选 `Pre-OS Env (RAID tools / SystemRescue)`；
4. 在「PXE → 客户端与监控」拿到该机 IP，`ssh root@<机器IP>`；
5. `curl -s <控制台>/pxe/pe/raid-tools.sh | sh` → 自动拉取 storcli/perccli/megacli 等
   （先在镜像库「工具下载」放好二进制）并打印当前阵列，之后直接敲 CLI 建卷。

### 验证

```bash
python -m pytest tests/ -q    # 847 passed, 1 skipped
# 实测：
#   GET /api/pxe-local/preboot  -> ready, kernel=/pxe/tree/systemrescue-13.03-amd64/sysresccd/boot/x86_64/vmlinuz
#   GET /pxe/pe/raid-tools.sh   -> 助手脚本（ASCII）
#   GET /api/pxe-local/menu     -> set default install-ubuntu（自动装机）
#   alma.ks / centos.ks         -> 第 11 行为 graphical，无 text/skipx
#   /api/pxe-local/isos         -> systemrescue tree_status=ready
```

### 现场待确认

1. Ubuntu（subiquity）本身只有 TUI，没有图形安装页；"每种系统自己的安装页面"在
   RHEL/CentOS/openEuler/Kylin 上是 anaconda 图形页，Ubuntu 是 TUI + 自动应答；
2. PE 走 HTTP 下发 1.2GB squashfs，客户端需要足够内存（官方建议 ≥1GB，服务器无虑）；
3. SystemRescue 的 sshd 默认后台运行 + ``nofirewall`` 已放行；生产网段如对口令有
   要求，请在「启动菜单 → 预启动环境」改 rootpass；
4. 串口/无显示环境装机请把该机器的 ``extra_params.installer_ui`` 设为 ``text``。

---

## Ubuntu Desktop 无人值守改为"用自己的桌面 ISO、零外网"（2026-11-13）

### 现场需求

"修复实现 ubuntu desktop 桌面安装的无人值守，使用我原始下载的 iso，不要依赖外网"。

### 为什么原来的路不行

老路是「live-server ISO 引导 + apt 装桌面」：桌面包要从**控制台 apt 代理**拉，
代理上游是公网镜像——现场断网/限速时桌面装机必败，且要拉约 2GB 包。
而 Ubuntu 桌面 ISO 的 ``pool/`` 只有 219 个 live 工具包（内核模块/固件），
桌面本体在 ``casper`` 的 **fsimage-layered squashfs** 里，**没法用 apt 从 ISO 装**。

### 做法

桌面条目改为直接引导用户自己的桌面 ISO：

```
kernel .../pxe/images/ubuntu-desktop-24.04/vmlinuz \
    autoinstall ip=dhcp root=/dev/ram0 ramdisk_size=6757776 \
    cloud-config-url=/dev/null \
    url=http://<控制台>/media/iso/ubuntu-24.04-desktop-amd64.iso \
    ds=nocloud-net;s=http://<控制台>/pxe/unattended/ubuntu-desktop-user-data/ --- \
    || echo NEED-RAM>=6GB-for-ubuntu-24.04-desktop-amd64.iso
```

* 整块 ISO 经 HTTP 下进客户端内存，casper 在**本地** loop 挂载并组装
  fsimage-layered 根文件系统 → 桌面随 squashfs 一起来，**装机全程零网络**；
* ``ramdisk_size`` 按 ISO 实际大小算（6.1GB → 6.75GB），不再写死 3.5GB；
* 内核/initrd 同源取桌面 ISO 的镜像目录（``ubuntu-desktop-24.04``，已提取）；
* 应答文件 ``source.id`` 桌面版改为 ``ubuntu-desktop``（桌面 ISO 默认源是精简的
  ``ubuntu-desktop-minimal``，要完整桌面必须显式指定）；
* late-commands 里的 apt 装桌面降级为**兜底**：第一行
  ``dpkg -s ubuntu-desktop && exit 0``——桌面已在系统里就立刻退出，不写 apt 源、
  不 update、不装包；只有现场没有桌面 ISO、退回 live-server ISO 的老路才会走 apt。

旧路（netboot=nfs 挂桌面解包树）正式废弃：snapd 种子约 1GB 预置 snap 时每次读
都走本项目自建的 Python NFS 服务（几十读/秒），客户端 I/O 被饿死——2026-11-12
现场 hung task 刷屏、3 分钟零变化。服务器条目不受影响，仍走 ``netboot=nfs``。

### 改了什么

| 位置 | 改动 |
|---|---|
| `xibmc/pxe_local/menu.py` | ``_ubuntu_live_iso`` 桌面条目改为优先桌面 ISO；新增 ``_desktop_image_key_for``；Ubuntu 分支新增"桌面 ISO → url= 整块进内存"子分支（manual 时不带 autoinstall/ds=nocloud，落到 Ubuntu 自己的安装页面） |
| `xibmc/unattended.py` | ``source_id`` 桌面版默认 ``ubuntu-desktop``；``_desktop_install_command`` 加 ``dpkg -s`` 前置退出（零外网兜底） |
| `data/pxe/images/ubuntu-desktop-24.04/` | 补提取桌面 ISO 的 vmlinuz/initrd（原来为空，桌面条目只能借服务器内核） |
| `data/pxe/unattended/*` | 12 份应答种子重新生成 |
| `tests/test_ubuntu_live_source.py` `tests/test_boot_menu_multi_os.py` `tests/test_nfs_menu.py` `tests/test_autoinstall_cmdline_order.py` `tests/test_menu_image_versions.py` | 按新策略更新：桌面绑定桌面 ISO、服务器仍走 NFS、manual 条目断言、计数断言扣除 `-manual` 变体 |

### 验证

```bash
python -m pytest tests/ -q    # 849 passed, 1 skipped
# 实测菜单条目：url=.../ubuntu-24.04-desktop-amd64.iso、ramdisk_size=6757776、
#   内核取 /pxe/images/ubuntu-desktop-24.04/、NEED-RAM>=6GB 提示
# 实测应答文件：source.id=ubuntu-desktop；apt 兜底命令带 dpkg -s 前置退出
# 实测 ISO 经 HTTP 可达：GET /media/iso/ubuntu-24.04-desktop-amd64.iso → 206
```

### 现场待确认

1. 客户端内存必须大于 ISO 体积（24.04 桌面 ISO 6.1GB → 建议 ≥7GB，服务器无虑）；
   不够时屏幕会显示 ``NEED-RAM>=6GB``，不会静默失败；
2. 真机装一台验证：桌面是否完整（GNOME/gdm3）、是否真的没有访问外网；
3. 若现场断网且**没有**桌面 ISO，只能退回 live-server ISO 老路（要外网），
   或把桌面 ISO 导入镜像库后重新解包。

---

## Ubuntu Desktop 24.04 PXE 无人值守：netboot ISO 瘦身（放弃"整盘进内存"）（2026-11-13）

### 现场需求

"帮我实现 Ubuntu Desktop 24.04 的引导无人值守安装，采用成熟的 pxe 引导安装方式，
放弃现有的实现方式"。

### 定位

成熟配方只有两条（官方/社区文档一致）：

1. ``url=`` 整块 ISO 进客户端内存 + ``autoinstall ds=nocloud-net;s=``；
2. ``netboot=nfs`` 挂解包树。

第 1 条是**上一版的实现**，也是 Ubuntu 桌面版唯一的成熟配方——但 Ubuntu 桌面版
**没有 netboot 包**，社区文档明确写着"Ubuntu 会把约 5.7G 的镜像一次性下载到内存中，
完成安装需要超过 6G 的内存"。第 2 条本项目 2026-11-12 现场已证伪：casper 挂
NFS 根后 snapd 种子约 1GB 预置 snap，每次读都走自建 Python NFS 服务（几十读/秒），
客户端 I/O 被饿死，hung task 刷屏。

所以"放弃现有实现方式"= 放弃"把 6.1GB 整盘拖进内存"这个不成熟变体，改用成熟配方的
**正确用法**：像 Ubuntu 官方 netboot 那样只带 casper 引导层。

### 做法：netboot ISO（瘦身）

从镜像库**已解包的桌面 ISO 树**里挑出真正需要的文件，用 mkisofs 重打成 netboot ISO：

| 打进 | 体积 | 说明 |
|---|---|---|
| `casper/minimal.squashfs` | 1.67 GB | 基础层（install-sources.yaml 的 ubuntu-desktop-minimal） |
| `casper/minimal.standard.squashfs` | 458 MB | 桌面层（完整桌面 `ubuntu-desktop`） |
| `casper/minimal*.squashfs` 语言层 | ~130 MB | 8 种语言包 |
| `casper/{vmlinuz,initrd}` | 86 MB | 内核 + initramfs |
| `.disk/` `boot/` | 12 MB | casper 读 cd_type/info |

**不打进**：`pool/`（1.9GB，只有 219 个 live 工具包，桌面装机用不到）、
`dists/`、`isolinux/`、`EFI/`、`preseed/`、`*.enhanced-secureboot*.squashfs`
（Secure Boot 变体）、`*.live.squashfs`（live 会话整层 868MB）。

结果：**6.1GB → 2.33GB**，内存门槛 **7GB → 4GB**，客户端首次下载量也少 3.8GB。
制作用硬链暂存（不复制数据），实测 7.6 秒完成。

菜单条目（其余参数不变，仍是标准配方）：

```
kernel .../pxe/images/ubuntu-desktop-24.04/vmlinuz autoinstall ip=dhcp \
  root=/dev/ram0 ramdisk_size=3228744 cloud-config-url=/dev/null \
  url=http://<控制台>/pxe/netboot/ubuntu-24.04-desktop-amd64-netboot.iso \
  ds=nocloud-net;s=http://<控制台>/pxe/unattended/ubuntu-desktop-user-data/ --- \
  || echo NEED-RAM>=4GB
```

没有 netboot ISO 时自动回落到整块桌面 ISO（老路，需 7GB），不影响既有部署。

### 改了什么

| 位置 | 改动 |
|---|---|
| `xibmc/pxe_local/ubuntu_netboot.py`（新） | netboot ISO 制作：文件筛选（排除 pool/Secure Boot 变体/live 整层）、mkisofs/genisoimage/xorriso 探测、硬链暂存、状态查询 |
| `xibmc/pxe_local/menu.py` | 桌面条目优先 `url=<netboot ISO>`；新增 `_ramdisk_for_path` / `_pxe_iso_path` / `_tree_name_for_iso`；`SERVE_ROLES` 加 `netboot` |
| `xibmc/api/routes/local_pxe.py` | `GET /pxe-local/ubuntu-netboot`、`POST /pxe-local/ubuntu-netboot/build`；`/pxe/netboot/{file}` 分发路由 |
| `web-xibmc/.../images/index.vue` | 镜像库新增「Ubuntu Desktop 网络启动 ISO（瘦身）」卡片：就绪状态、体积/内存门槛、一键制作/重新制作、缺工具时告警 |
| `tests/test_ubuntu_netboot_iso.py`（新） | 5 例：文件筛选、内存提示、状态、有/无 netboot ISO 两种菜单路径 |
| `tests/conftest.py`（新） | autouse 夹具把 netboot 目录隔离到临时目录——否则菜单测试会因为开发机上真有 netboot ISO 而断言错路径 |

### 验证

```bash
python -m pytest tests/ -q    # 854 passed, 1 skipped
# 实测制作：2.33 GB / 600 文件 / 全硬链 / 7.6 秒
# 实测菜单：url=.../pxe/netboot/ubuntu-24.04-desktop-amd64-netboot.iso、
#           ramdisk_size=3228744、NEED-RAM>=4GB
# 实测分发：GET /pxe/netboot/...iso → 206
```

### 现场待确认

1. 真机装一台验证 4GB 内存机器能否走通（netboot ISO 2.33GB + 768MB 余量）；
2. 控制台机器 PATH 里要有 mkisofs / genisoimage / xorriso（本机用的是 VMware 自带
   的那个）；没有时镜像库卡片会提示，菜单自动回落到整块 ISO 老路；
3. 若以后要更小（<2GB），只能换 `ubuntu-desktop-minimal` 源（精简桌面，1.67GB），
   或改走 live-server + apt（要走外网，现场已否）。

---

## Ubuntu Desktop 装机卡在 snapd.seeded（2026-11-13）

### 现象

netboot ISO 无人值守装 Ubuntu Desktop 24.04，装完关机时卡住不再往下走：

```
[ OK ] Stopped NetworkManager-wait-online.service
Stopping NetworkManager.service
[ OK ] Stopped NetworkManager.service
Starting sysstat-collect.service - system activity accounting tool..
[FAILED] Failed to start snapd.seeded.service - Wait until snapd is fully seeded.
```

### 定位

这是**离线环境下 snapd 种子失败拖住关机流程**，与装机本身成功与否无关：

- Ubuntu Desktop 的 live 环境预置约 1GB 的 snap（firefox / gnome-42-2204 /
  core22 / snap-store / thunderbird …），关机时 `snapd.seeded.service` 要等种子
  进程收尾；
- 内网没有 snap store，种子必然失败 → 关机流程停在最后一步，机器再也不重启
  （客户机 CPU 归零、屏幕只剩那一行 FAILED）；
- 同一颗雷也会在**目标系统第一次开机**时炸：离线 seed 永远成功不了，每次开机/关机
  都卡一段并刷 FAILED。

与 2026-11-12 那次 `apt 装桌面` 的 snapd 事故同源（那次是 snap 的 configure hook
`mkdir: Permission denied` 让 dpkg 退 1），这次是 seed 等待拖住关机。

### 改了什么

`xibmc/unattended.py` 新增两条 late-command，随 Ubuntu autoinstall 应答文件下发：

| 位置 | 命令 | 作用 |
|---|---|---|
| live 环境（所有 Ubuntu 条目） | `systemctl mask snapd.seeded.service \|\| true` | 装机结束关机不再等种子 → 不再卡死 |
| 目标系统（仅桌面版） | `curtin in-target … systemctl mask+disable snapd.seeded.service snapd.apparmor.service` | 装机后第一次开机/关机不再等种子 |

两个刻意的取舍：

1. **live 环境只 mask `snapd.seeded`，不动 `snapd.apparmor`**——live 环境里
   subiquity 自己就是 snap，mask 掉 apparmor 会让 snap 程序跑不起来，有把装机器
   本身搞挂的风险；"等种子"这件事本身没有存在价值，屏蔽它是安全的；
2. **目标系统两个都 mask**——桌面版预置的 snap 离线本来就起不来，GNOME 本体是 deb
   装的、不依赖 snap 种子；要保留原行为（有外网、真要 snap）在机器档案
   `extra_params.keep_snapd_seeded` 置 on 即可。

服务器版只加 live 环境那一条：live-server ISO 只预置 `snap:subiquity`，种子秒级完成，
不值得动目标系统。

### 验证

```bash
python -m pytest tests/ -q    # 857 passed, 1 skipped
# tests/test_ubuntu_netboot_iso.py 新增 3 例：桌面双面屏蔽、keep_snapd_seeded 开关、
#   服务器版只屏蔽 live 环境
# tests/test_wipe_disks.py：late-commands 计数 6 → 7（新增 live 环境 snapd 屏蔽）
# 实测 data/pxe/unattended/ubuntu-desktop-user-data 第 168/169 行即两条屏蔽命令
```

### 现场待确认

1. 重装一台 Ubuntu Desktop：关机应直接走到重启，不再停在 snapd.seeded；
2. 若开机后 GNOME 里 snap 应用（firefox / snap-store）不可用——预期之内（离线无
   snap store），需要浏览器时装 `firefox-esr` 纯 deb 包或配内网 snap 代理；
3. 之前那台卡住的机器：手动 power cycle 后应能进系统（装机其实已完成），
   到「PXE → 客户端与监控」把它的装机状态改回待装机即可重装。
