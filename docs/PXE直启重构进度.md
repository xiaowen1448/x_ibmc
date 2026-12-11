# PXE 直启重构进度交接（iVentoy 化：抛弃解包、按需读 ISO 内部文件）

> **2026-11-17 更新：去掉 iVentoy，改用 netboot.xyz。**
> - 删除 `xibmc/pxe_local/iventoy.py`、`_ipxe_iventoy/`、`tools_pxe/build_ipxe_rom.py`、
>   `tools_pxe/fetch_iventoy_rom.py`、tftpboot 里的 `iventoy-*` ROM；
> - 新增 `xibmc/pxe_local/nbx.py`（引导层：`$$NBX_*$$` 变量 + 各家族引导行）与
>   `xibmc/pxe_local/nbx_menu.py`（netboot.xyz 风格层级菜单 + 单机 MAC 绑定）；
> - 新增 `tools_pxe/fetch_netbootxyz.py`（上游菜单集 + netboot.xyz 固件 → `data/pxe/netbootxyz/`）；
> - DHCP 对 iPXE 客户端改发 `/pxe/boot.ipxe`（reporter），用 iPXE 运行期变量上报
>   客户端掩码/网关/DNS/MAC，不再依赖改版 ROM 的 URL 后缀；
> - Ubuntu 从 `sanhook -s` 零内存档改为 netboot.xyz 同款 `url=` 整块进内存（stock iPXE 可跑）；
> - 磁盘选择类变量（`VT_LINUX_DISK_*`）移除，改在应答文件里让安装器自己选盘。
> 下文保留历史过程记录，阅读时以本节为准。

> 接手时先读本文件顶部的「当前状态」与「下一步」，再按「已完成明细」对账。
> 方案讨论见本次会话；两个关键决策已由用户确认（见下）。

## 当前状态（2026-11-16 收工，全部收尾完成）

| 项 | 状态 |
|---|---|
| 服务端 eiso 按需读 ISO 内部文件 | ✅ 完成并有测试（45 例） |
| iVentoy 协议层（VT 变量 / 探测 / 直启条目） | ✅ 完成 |
| 菜单三条链路改直启（classic / 模板 / grub） | ✅ 完成 |
| DHCP 引导文件名 `01-` 标记（可配置） | ✅ 完成 |
| 删除解包模块与孤儿测试 | ✅ 完成 |
| **全量测试** | ✅ **748 passed / 1 skipped / 0 failed**（2026-11-16） |
| **删除磁盘数据（30GB trees + 9.8GB images + 3.3G netboot + 1.7G apt-cache）** | ✅ 已完成（2026-11-16，`data/images` 36G 源 ISO 保留） |
| **并入 D:\PXE 源码 + ROM 构建脚本** | ✅ 已完成（`_ipxe_iventoy/` 快照 + `tools_pxe/build_ipxe_rom.py` + `bootfiles.py` ROM 切换 + `pxe_local.rom_source` 设置 + 前端开关 + 8 例回归测试） |
| 前端页面清理（解包进度 / netboot / preboot 面板） | ✅ 已完成（`iso-catalog-card` 改 eiso 寻址列、`images` 页删 netboot 面板、`menu` 页删 PE 面板、`pxeLocal.ts` 删 10 个死接口并加 eiso API；typecheck + build 通过） |
| 文档（使用手册 / 目录结构 / README）更新 | ✅ 已完成（直启架构、sanhook/url 两档、ROM 切换、数据清理说明） |

### 2026-11-16 本次收工明细

- **用例间污染已修**（原 10 failed）：根因是
  `tests/test_boot_menu_manual_entries.py::_patch_catalog()` 直接改
  `iso_catalog.ISOCatalog` 模块属性却从不还原（docstring 谎称会还原），
  替身泄漏到同进程后续用例（`register_iso` / `get_by_filename` 等
  AttributeError）。改为该模块 autouse 夹具 `_restore_catalog` 用完还原；
  `tests/iso_fakes.py` 的 `iventoy._PROBE_CACHE` 裸赋值也改成 monkeypatch
  （假 ISO 路径 mtime/size 全同，探测缓存会跨用例撞键）。
- **`auto_confirm` 已实现**（原 5 failed，用户确认补做）：
  `xibmc/unattended.py::_auto_confirm_script()`——early-commands 第二段，
  VGA 盯 `/dev/vcs1` 出现 "Continue with autoinstall" 即
  `printf 'yes\n' > /dev/tty1`；内核行带 `console=ttyS0` 时改喂
  `/dev/ttyS0`（串口无 vcs，按 2s 节奏喂，tty 输入缓冲 hold 住这行）。
  与 `wipe_disks` 互相独立，`extra_params.auto_confirm` 可关。

### 2026-11-16 收尾明细（ROM / 前端 / 文档）

- **ROM**：`_ipxe_iventoy/` = `D:\PXE\iPXE\ipxe-bd13697` 快照（树保持原样，
  说明写在 `_ipxe_iventoy/README.x-ibmc.md`）；`tools_pxe/build_ipxe_rom.py`
  构建脚本（WSL 优先 / Docker 兜底 / 原生 Linux，参数对齐 iVentoy 的
  `src/build.sh`）；`bootfiles.py` 加 `IVENTOY_ROM_FILES` + `rom` 参数
  （选 iventoy 时其 ROM 名排候选最前，未构建自动回落官方）；
  `service.py` 加设置项 `pxe_local.rom_source`（official/iventoy）并接通
  service/go_backend/local_pxe 全部调用点；`config.py` 加 `IPXE_SRC`。
- **前端**：删 `pxeLocal.ts` 里 10 个死接口（preboot/ubuntu-netboot/
  extract/unpack/iso-trees）、`images/index.vue` 的 netboot 面板与
  「全部解包」、`pxe/menu/index.vue` 的 PE 面板；`iso-catalog-card.vue`
  的「解压目录/解包」两列换成 **eiso 寻址列**（`/pxe-local/eiso`）；
  `boot-files-card.vue` 加「引导 ROM 来源」下拉。typecheck + build 通过。
- **文档**：`docs/使用手册.md`（6.5 安装源表改 eiso、6.6 整节重写为
  sanhook/url 两档、首次使用加 ROM 构建步骤）、`docs/目录结构.md`
  （模块表删 5 个已删模块、加 eiso/iventoy、data/pxe 子树实况、
  清理清单）、`README.md`（能力表/传输表/目录树/环境变量）。
- **踩过的坑**：路由里用 `pxe_local.rom_source()` 报
  `module 'xibmc.pxe_local' has no attribute 'rom_source'`——路由拿的是**包**，
  service 的新符号要在 `pxe_local/__init__.py` 再导出；单测直接 import
  service 抓不到，已补路由级回归（`test_boot_files_route_honours_rom_source`）。

## 两个已确认的决策

1. **ROM**：D:\PXE 源码快照入库（`_ipxe_iventoy/`）+ 构建脚本，ROM 可切换；
   默认仍用现有官方 iPXE 二进制，两者都能工作。
2. **Ubuntu 安装源**：默认 `sanhook` 挂 ISO 块设备 + `iso-scan/filename=`
   （内存零占用），`url=` 整块进内存作为可切换的回退档
   （设置项 `pxe_local.ubuntu_source`，值 `sanhook` / `url`）。

## D:\PXE 是什么（分析结论）

iVentoy **开源出来的那部分**：`iPXE/ipxe-bd13697/src/` 是一套被改造过的
iPXE 源码。关键事实：

- `core/grub/` 内嵌 GRUB（iso9660/ext2/squashfs/zfs + loopback），
  `core/grub/kern/ipxe_grub.c` 让 GRUB 文件访问走 iPXE HTTP；
- `net/tcp/httpblock.c` 提供 HTTP 块设备（512 字节块走 Range），
  因此 `sanboot http://…` 能把 ISO/磁盘镜像当块设备直启；
- `net/udp/dhcp.c:379` 有补丁：**DHCP OFFER 的 bootfile 不含 `01-` 就整包
  丢弃（连 IP 一起丢）** → 用这块 ROM 时本服务下发的菜单 URL 必须带 `01-`
  （`service.iventoy_marker()`，默认 `01-`，可置空退回官方 iPXE）；
- **`grub_main()` 只声明未定义** —— iVentoy 的菜单/ISO 直启运行时是闭源的，
  所以照这个源码编译出来的 ROM 只是"带 iVentoy 校验钩子的 iPXE"，
  不能自己实现直启+无人值守。**服务端协议才是可移植的部分**，
  本项目复刻的是服务端（`/eiso` `/riso` `01-` 标记 `$$VT_*$$` 变量）。

## 新增文件

| 文件 | 作用 |
|---|---|
| `xibmc/pxe_local/eiso.py` | **核心**：用 `pycdlib.get_file_byte_extents()` 按字节区间直读 ISO 内部文件，零解包。句柄池（LRU + 空闲 TTL）、虚拟寻址索引（数字 ID + PMD5，PMD5 = ISO 相对路径 MD5，与 iVentoy 一致）、目录列举、`EisoFile`（seek/read/read_range） |
| `xibmc/pxe_local/iventoy.py` | `$$VT_XXX$$` 变量扩展（MAC/IP/掩码/网关/端口/镜像 URL；磁盘类变量展开为空——ROM 无上报通道）、`probe_iso()` 探测各家族 kernel/initrd/Windows 五件套/ESXi、`boot_lines()` 生成直启条目、`ramdisk_size_kb()` |
| `xibmc/api/routes/eiso.py` | `GET/HEAD /pxe/eiso/{id\|pmd5}[/<内部路径>]`、`/pxe/riso/{id\|pmd5}.iso`：Range/ETag/304/目录索引 HTML |
| `tests/iso_fakes.py` | 合成 ISO 索引替身（`fake_index` fixture），单测不依赖真实 ISO |
| `tests/iso_builder.py` | 用 pycdlib **真造**微型 ISO（Joliet/UDF/ISO9660 三种命名空间） |
| `tests/test_eiso.py` | 45 例：字节级一致、随机区间、三命名空间、HTTP 语义、探测、句柄池 |

## 改写 / 删除

改写：
- `xibmc/pxe_local/menu.py`：`default_menu()` 改为 ISO 目录记录驱动，
  条目走 `iventoy.boot_lines()`；装机家族排序在前；`default_iso_id` 钉默认项；
  版本过滤（`versions` 参数）。删掉 `_guess_iso`/`ubuntu_live_source`/
  `_tree_repo_url`/`_live_ramdisk_size` 等旧 helper
- `xibmc/pxe_local/menu_template.py`：`_build_entry_lines()` 委托
  `iventoy.boot_lines()`（三条菜单链路同一套逻辑）；删 `_wimboot_entry_lines`/
  `_esxi_entry_lines`
- `xibmc/pxe_local/grubcfg.py`：`dist_for()`/`_chain_url()` 走 eiso
- `xibmc/pxe_local/iso_catalog.py`：去掉 extract/unpack/tree；登记即 ready
- `xibmc/pxe_local/service.py`：去 NFS/tree 装配；新增
  `SET_UBUNTU_SOURCE` / `SET_IVENTOY_MARKER` / `iventoy_marker()`；
  `_menu_url()` 带 `01-` 标记
- `xibmc/api/routes/local_pxe.py`：删 extract/extracted/iso-trees/unpack/
  netboot/preboot 路由与 `_iso_dist` 旧实现；`/pxe/esxi-boot.cfg` 改为读
  eiso 并重写内核/模块地址；新增 `/pxe-local/eiso`、`/pxe-local/eiso/refresh`；
  菜单路由同时认 `/pxe/menu.ipxe` 与 `/pxe/01-menu.ipxe`
- `tests/conftest.py`：`iso_dir` fixture + autouse ISO 目录隔离
  （打在 `config.ISO_DIR` 上，用例可覆盖）

删除（模块）：`iso_extractor.py`、`tree.py`、`nfsd.py`、`ubuntu_netboot.py`、
`preboot.py`
删除（测试）：`test_nfsd.py`、`test_nfs_handle_stability.py`、`test_preboot_env.py`、
`test_ubuntu_netboot_iso.py`、`test_iso_extract_versioned.py`、
`test_iso_tree_unpack.py`、`test_auto_unpack.py`、`test_nfs_menu.py`、
`test_ubuntu_live_source.py`
重写（测试）：`test_boot_menu_multi_os.py`、`test_boot_menu_manual_entries.py`、
`test_menu_image_versions.py`、`test_autoinstall_cmdline_order.py`、
`test_install_source_dist.py`、`test_menu_template_answer_file.py`、
`test_nocloud_seed_dir.py`、`test_pxe_local_phase3.py`（部分）、
`test_image_versions.py`（删后半）

## 下一步（按顺序）

（2026-11-16：1-5 全部完成，见上方「本次收工明细」与状态表。剩余事项：）

1. ~~查用例间污染~~ ✅ 已修（`_patch_catalog` 不还原 → autouse 夹具还原）
2. ~~删数据释放空间~~ ✅ 已删（`data/images` 36G 源 ISO 保留）
3. ~~ROM 快照 + 构建脚本~~ ✅ 已做。**真机还没构建过 ROM**：本机 WSL 只有
   docker-desktop 后端、无通用 Linux 发行版，需要用户在 WSL/Docker/Linux 上跑
   `python tools_pxe/build_ipxe_rom.py`（默认 efi64；产物落
   `data/pxe/tftpboot/iventoy-snponly.efi`），再在「PXE 服务 → 引导文件」卡片
   把 ROM 来源切成 `iventoy`（标记保持 `01-`）。
4. ~~前端清理~~ ✅ 已做（typecheck + build 通过）
5. ~~文档更新~~ ✅ 已做

## 关键设计备忘

- **eiso 命名空间链**：Joliet → Rock Ridge → UDF → ISO9660。
  探测时要求"根目录真有内容"才算选中（pycdlib 造的 ISO 常带空 Joliet 卷，
  只按"不报错"挑会全表列不出来——这是合成 ISO 测出来的真实 bug）。
  ISO9660 的名字带 `;1` 且全大写：列目录剥 `;1`，取字节区间要翻回
  `_real_path()`，目录 walk 要大小写规范化 `_canonical_dir()`。
- **`_read_range` 的区间换算**：extents 是**绝对文件偏移**，start/end 是
  文件内相对偏移，不能直接比（第一版就是这么错的，读出来全空）。
- **Windows 介质是纯 UDF**（无 Joliet/RR），漏了 UDF 命名空间 Windows 全线导不动。
- **ESXi**：没有 vmlinuz，走 `chain bootx64.efi -c /pxe/esxi-boot.cfg?iso_id=N`
  + `kernel mboot.c32 -c …`；boot.cfg 由服务端读 ISO 后把 kernel/modules
  绝对化成 eiso 地址。
- **generic/工具盘**：探不到内核就 `sanboot <riso>`（比报错有用）。
- **`inst.ks.sendmac inst.ks.sendsn`** 必须带（anaconda 靠它上报 MAC/序列号，
  服务端才能渲染该机器的应答文件）——差点漏掉，`test_pxe_local_phase3.py` 钉着。
