# x_ibmc · 批量带外服务器编排与无人值守装机系统

BMC 资产台账 + RAID 配置 + **多系统无人值守装机** + PXE 网络启动 + GPU 驱动安装 + openGauss 数据库安装 + 远端日志拉取。

一套系统覆盖 Ubuntu / Debian / CentOS / Rocky / AlmaLinux / openEuler / Kylin / Fedora / openSUSE / SLES / VMware ESXi / Windows 的 PXE 引导与自动安装。

- **前端**：`web-xibmc/`（Vue3 + TypeScript + ant-design-vue，基于 vue-vben-admin 的 `@vben/*` 包，源码已并入本项目）
- **控制台 / 业务 API**：Python 3.10+ / FastAPI
- **PXE 网络引擎**：Go 1.25+（netboot：DHCP/ProxyDHCP + TFTP + HTTP Boot + SMB）+ Python 自带的 DHCP/TFTP 服务
- **客户端第一阶段固件**：官方 iPXE 二进制（`boot.ipxe.org`，`pxe_local/bootfiles.py` 在线获取）；netboot.xyz 自家固件与上游菜单集可选落地（`tools_pxe/fetch_netbootxyz.py` → `data/pxe/netbootxyz/`）

> 目录逐项说明见 [`docs/目录结构.md`](docs/目录结构.md)；使用步骤见 [`docs/使用手册.md`](docs/使用手册.md)。

---

## 快速开始

```bat
REM Windows
scripts\start-all.bat
```

```bash
# Linux
./scripts/start-all.sh
```

启动后打开 <http://127.0.0.1:8787/>。

---

## 首次使用需要先构建两样东西

```bash
# 1. 前端界面（web-xibmc SPA，源码就在本项目里）
scripts\build-web.bat          # Windows
./scripts/build-web.sh         # Linux

# 2. Go PXE 引擎（PXE 网络层，可选）
cd D:/xiaowen_1448/x_ibmc
python -m pip install -r requirements.txt
python tools_pxe/build_netboot.py
```

> Go 引擎那步可以跳过：缺 Go 二进制则 PXE 只能切到 `local` / `remote` 后端
> （`local` 后端自带 DHCP/TFTP/eiso，功能完整）。
> 前端产物 `web-xibmc/dist` 是控制台唯一界面，缺失时启动脚本会报错退出。
> 懒人模式：`scripts\start-all.bat --build-all` 会把两样都构建再启动。
>
> 前端源码位于 `web-xibmc/`，它通过 `node_modules` 符号链接复用
> `D:/xiaowen_1448/vue-vben-admin` 的 `@vben/*` 包（该仓库保持原样、不被修改）。
> 链接失效时执行 `powershell -ExecutionPolicy Bypass -File scripts\link-web-deps.ps1` 重建。

---

## 核心能力

### 1. 无人值守装机（多系统）

| 系统家族 | 应答文件 | 安装源（内网传输） | 引导链路 |
|---|---|---|---|
| Ubuntu Server / Desktop | `autoinstall` user-data（NoCloud） | `url=<riso>` 整块进 tmpfs（stock iPXE 即可，需内存 ≥ ISO 大小 + 2GB，菜单带 NEED-RAM 提示） | iPXE |
| Debian | `preseed` | kernel/initrd 走 eiso 按需读 | iPXE |
| CentOS / Rocky / Alma / Fedora | `kickstart` | **eiso 内部目录**（`inst.repo=<eiso 根>/`，anaconda 按需读 Packages/repodata） | iPXE |
| openEuler / Kylin / Anolis / UOS | `kickstart` | eiso 内部目录 | iPXE |
| openSUSE / SLES | `autoyast` | kernel/initrd 走 eiso | iPXE |
| VMware ESXi | weasel `kickstart` | chainloader `bootx64.efi` + 动态 `boot.cfg`（地址走 eiso） | iPXE |
| Windows Server / Desktop | `autounattend.xml` | wimboot 五件套全部取自 eiso | **仅 iPXE** |

**每条安装条目都有两档**：
- **无人值守（auto）**：带应答文件参数，装完自动重启，全程无人值守；
- **交互式（manual）**：内核与安装源完全一致，只去掉应答文件参数，机器停在
  **该系统自己的安装页面**（Ubuntu subiquity / anaconda 图形页 / ESXi weasel / Windows Setup），
  由人工逐项点完。

菜单构建器里逐条切换，也可以用「交互式安装条目」开关整体关掉 manual 孪生条目。

> **全部走 eiso 按需读**：ISO 登记即就绪，内核 / initrd / 安装源 / wimboot
> 五件套全部现场按字节区间直读（`/pxe/eiso/id/<n>/<内部路径>`），零解包、
> 客户端不吃内存。Ubuntu 的 kernel/initrd 走 eiso 按需读，squashfs 用
> `url=` 整块进 tmpfs（netboot.xyz 同款做法，官方 iPXE 二进制即可跑）。
> 排查步骤见 [`docs/使用手册.md`](docs/使用手册.md) 第 6.6 节。

### 2. 装机方案（按系统/版本组织自动安装配置）

`配置 → 装机方案` 里按 `os_type`（+ 可选 `version`）建方案，每条方案定义：

- 分区定义（自动分区 / 结构化分区表，含 `/boot/efi`、swap、LVM）
- root 密码（加密落库，接口只回 `has_admin_password`）
- 额外普通用户、时区、DNS
- 网络（DHCP / 静态 IP + 掩码 + 网关）
- RAID 预配置（级别、盘位、热备）

菜单条目绑方案后，**应答文件自动按方案渲染并落到 `data/pxe/unattended/`**
（版本化命名，如 `alma-9-ks` / `ubuntu-24.04-user-data`），不需要再手动点「生成脚本」。

解析优先级：页面显式绑定 → 版本精确匹配 → 该系统通用 → 全局默认方案 → 全局默认值。
**没建方案时行为与以前一致**（用全局默认值）。

### 3. 内网安装包传输

PXE 客户端通常在没有外网出口的网段里，控制台自己当网关与源站：

| 通道 | 路径 | 用途 |
|---|---|---|
| eiso 按需读 | `/pxe/eiso/id/<n>/<内部路径>`、`/pxe/eiso/pmd5/<md5>/<路径>` | 内核 / initrd / RHEL 系 `inst.repo` / wimboot 五件套，按字节区间直读，零解包 |
| HTTP ISO | `/pxe/riso/id/<n>.iso` | 整块 ISO：Ubuntu `url=` 进 tmpfs，支持 Range 断点续传 |
| HTTP 引导文件 | `/pxe/eiso/<键>/<内部路径>` | 内核 / initrd / wimboot 五件套 |
| apt 反向代理 | `/apt/` | Ubuntu Desktop 装机要拉约 2GB 包，控制台代取并缓存 |
| NoCloud 种子目录 | `/pxe/unattended/<种子文件名>/user-data` | cloud-init 按目录取 user-data + meta-data |

ISO **登记即就绪**（探测 ISO 内部引导文件带缓存），菜单直接用 eiso 地址，
不再整盘解包、不再让客户端把整块 ISO 下进内存。

### 4. 引导链路

```
固件 → DHCP(本服务) 拿到 bootfile → TFTP 下载 iPXE
     → iPXE 再次 DHCP 拿到菜单 URL → HTTP 下载菜单
     → 按菜单经 HTTP（eiso 按需读 / riso 整块）拉 vmlinuz/initrd/squashfs 并启动
```

- **两条菜单链路**：经典生成菜单（`menu.py`，按 ISO 目录自动生成）与
  菜单构建器（`menu_template.py`，条目存库、可逐条配置）。
- **per-client 绑定**：客户端按 MAC/IP 绑定模板或单 ISO，第一次引导就装对系统；
  装机完成的回调会清掉绑定，重启后不会再重装。

### 5. 带外与周边

- **iBMC 批量扫描**（`服务器配置 → iBMC 批量扫描`）：多个网段/范围一次扫完，Redfish
  指纹确认 + 厂商关键字识别，认不出时用默认凭据登录补识别；命中设备**自动用默认密码
  登录匹配**，并抓取电源/健康/传感器状态与机型配置摘要（型号/序列号/BMC 与 BIOS
  版本/主机名/UUID/部件号/CPU/内存/磁盘/固件版本）。结果表上直接带接口测试那一套按钮（连接测试、库存采集、
  电源、启动项、引导顺序、虚拟媒体、BIOS、RAID、KVM、截图、固件），可逐台或批量入库
- **BMC 资产**：Redfish / IPMI 适配，电源、引导设备、KVM、固件、BMC 网络配置
- **RAID**：`%pre` 脚本生成与校验，支持 PE 环境远程配置
- **机器档案**：序列号 / hostname / MAC / os_id / 网络；应答文件按序列号渲染
- **GPU 驱动**：驱动包登记、安装编排
- **openGauss 数据库安装**：基于 GaussInstaller 流程，支持 openEuler 20.03 / 22.03、x86_64 / aarch64、SSH 探测、流式日志与任务记录
- **日志拉取**：SSH / SFTP / agent 三种通道
- **任务中心**、**操作记录**、**售后技术支持**、**接口自测**
---

## 常用命令

| 操作 | Windows | Linux |
|---|---|---|
| 启动（后台） | `scripts\start-all.bat` | `./scripts/start-all.sh` |
| 启动（前台看日志） | `scripts\start-all.bat --foreground` | `./scripts/start-all.sh --foreground` |
| 停止 | `scripts\stop.bat` | `./scripts/stop.sh` |
| 重启 | `scripts\restart.bat` | `./scripts/restart.sh` |
| 快速重启（不动 PXE） | `scripts\restart-quick.bat` | — |
| 构建前端 | `scripts\build-web.bat` | `./scripts/build-web.sh` |
| 构建 Go 引擎 | `python tools_pxe\build_netboot.py` | `python3 tools_pxe/build_netboot.py` |
| 获取 netboot.xyz 产物 | `python tools_pxeetch_netbootxyz.py` | 上游菜单集 + netboot.xyz 固件 → `data/pxe/netbootxyz/` |
| 跑测试 | `python -m pytest tests/ -q` | 同左 |
| 前端开发服务器 | `cd web-xibmc && npm run dev`（端口 5666） | 同左 |

---

## 打包分发给其他机器（一键安装）

在**开发机**上打包（Windows / Linux 均可，产物跨平台通用）：

```bat
REM Windows
scripts\package.bat
```

```bash
# Linux
./scripts/package.sh
```

产物在 `dist-package/`：`x_ibmc-<版本>-<系统>-<架构>.zip`（含 Python 包、前端产物、
Go PXE 引擎、依赖清单与安装脚本）。常用参数：

| 参数 | 作用 |
|---|---|
| `--build-web` | 先重新构建前端 SPA（产物已存在时自动跳过） |
| `--build-go` | 先重新构建 Go PXE 引擎 |
| `--with-tools` | 一并打包 `tools_remote` / `tools_system` 运维脚本 |
| `--skip-zip` | 只生成目录不压缩 |

传到目标机器后（**只需要 Python 3.10+，不需要 Node / Go**）：

```bat
REM Windows：解压 → 双击
install.bat
REM 需要开机自启：
install.bat service
```

```bash
# Linux：解压 → 执行
tar xf x_ibmc-*.zip && cd x_ibmc-*
./install.sh
# 需要开机自启：
sudo ./install.sh --service
```

安装脚本会自动：建 `.venv` 虚拟环境 → 装依赖 → 建 `data/` `logs/` → 生成 `xibmc.env`
→ 启动服务并打印地址。日常启停用包内的 `run.bat` / `run.sh` 与 `stop.bat` / `stop.sh`，
详见包内 `README-部署.txt`。

---

## 目录结构

```
x_ibmc/
├── xibmc/            Python 源码（api/ pxe_local/ logpull/ adapters/ catalog/ discovery/）
├── web-xibmc/        控制台前端源码（Vue3 SPA，构建产物 dist/ 由 FastAPI serve）
├── tests/            pytest 测试（46 个文件 / 748 条用例）
├── scripts/          启动 / 停止 / 重启 / 构建 / 打包脚本
├── docs/             使用手册、启动手册、目录结构、架构说明
├── tools_pxe/        Go 引擎构建与 PXE 现场诊断工具
├── tools_remote/     远程主机运维脚本（SSH）
├── tools_system/     远程主机系统修复脚本
├── _netboot_ref/     Go PXE 引擎源码（上游 netboot 快照）
├── data/pxe/netbootxyz/  netboot.xyz 产物（上游菜单集 menus/ + 自家固件）
├── 接口文档/          厂商带外接口笔记
├── data/             运行期数据（数据库 / ISO / 应答文件）
├── logs/             运行日志
└── dist-package/     打包产物
```

---

## 文档

| 文档 | 内容 |
|---|---|
| [`docs/使用手册.md`](docs/使用手册.md) | **从这里开始**：使用步骤、菜单说明、常见问题 |
| [`docs/启动手册.md`](docs/启动手册.md) | 环境要求、后台运行、开机自启、打包发布、systemd |
| [`docs/目录结构.md`](docs/目录结构.md) | 逐目录/逐文件说明 + 可清理清单 |
| [`docs/UI重构与Go引擎.md`](docs/UI重构与Go引擎.md) | 新架构、Python/Go 分工、改动清单、回滚方式 |
| [`docs/PXE重构进度.md`](docs/PXE重构进度.md) | PXE 侧重构过程记录（现场问题与结论） |
| [`docs/日志拉取.md`](docs/日志拉取.md) | 日志拉取通道选型与使用 |
| [`接口文档/`](接口文档/) | 厂商带外接口文档 |

---

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `XIBMC_HOST` | 自动探测局域网 IP | 监听地址；`0.0.0.0` 允许其他机器访问 |
| `XIBMC_PORT` | `8787` | 控制台端口 |
| `XIBMC_DATA_DIR` | `./data` | 数据目录 |
| `XIBMC_WEB_DIST` | `./web-xibmc/dist` | 前端产物目录 |
| `XIBMC_MEDIA_BASE_URL` | 按客户端网段动态解析 | 菜单里公布的 HTTP 根地址 |
| `XIBMC_ISO_DIR` | `./data/images` | ISO 目录（旧布局） |
| `XIBMC_SECRET` | `change-me-xibmc` | **凭据加密密钥，生产必须改且改后不要再次变更** |
| `XIBMC_GO_PXE_BIN` | `./_netboot_ref/bin/netboot` | Go PXE 引擎二进制 |
| `XIBMC_NETBOOTXYZ_DIR` | `./data/pxe/netbootxyz` | netboot.xyz 产物目录（菜单集 / 固件） |
| `XIBMC_VERIFY_TLS` | `0` | BMC 证书校验：0=跳过，1=校验 |

完整列表见 [`.env.example`](.env.example)。

---

## 安全提示

控制台**默认零鉴权**，且 `start-all` 默认监听 `0.0.0.0`。接口包含下电、删阵列、固件升级、读取 SSH 明文口令等高危操作，请勿直接暴露到不可信网络。只允许本机访问：

```bat
set XIBMC_HOST=127.0.0.1
scripts\start-all.bat
```

Windows 的 `autounattend.xml` 会以明文存放 Administrator 密码，请限制
`data/pxe/unattended/` 目录的访问权限。
