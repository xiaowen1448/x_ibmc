# x_ibmc · 批量带外服务器编排与无人值守装机系统

BMC 资产台账、设备发现、硬件采集、RAID 与电源操作、无人值守应答文件生成、镜像库、GPU 驱动管理、压力测试、操作系统配置日志采集和操作审计。

- 前端：`web-xibmc/`，Vue 3 + TypeScript + ant-design-vue。
- 后端：`xibmc/`，Python 3.10+ + FastAPI。
- 数据：SQLite，默认位于 `data/xibmc.db`。
- 网络工具：独立 TFTP、DNS、SNTP、Syslog 服务。

## 快速开始

```bat
REM Windows
scripts\start.bat
```

```bash
# Linux
./scripts/start.sh
```

启动后访问 <http://127.0.0.1:8787/>。

`start.bat` / `start.sh` 会自动创建 `.venv`、安装 `requirements.txt`、检查前端产物并后台启动。已安装依赖时可用 `--skip-install` 快速启动。

## 首次使用

```bash
python -m pip install -r requirements.txt
scripts\build-web.bat          # Windows
./scripts/build-web.sh         # Linux
```

前端产物位于 `web-xibmc/dist/`，由 FastAPI 直接提供静态文件服务。前端依赖复用相邻仓库 `D:/xiaowen_1448/vue-vben-admin` 的 `@vben/*` 包；链接失效时执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\link-web-deps.ps1
```

## 核心能力

### BMC 与硬件

- BMC 资产台账、Redfish/IPMI 适配、厂商差异处理。
- 单目标与批量 iBMC 扫描、指纹识别、默认凭据匹配。
- 电源、启动项、虚拟媒体、BIOS、RAID、固件、KVM 与截图。
- 硬件信息采集、导入导出和报表。

### 装机与系统配置

- Ubuntu、Debian、CentOS、Rocky、AlmaLinux、openEuler、Kylin、Fedora、openSUSE、SLES、ESXi、Windows 等系统的应答文件生成。
- Kickstart、Preseed、Autoinstall、AutoYaST、Autounattend 格式支持。
- 装机方案按操作系统和版本组织，支持分区、密码、网络、DNS、时区与 RAID 参数。
- 操作系统配置记录、模板管理、SSH/IPMI 操作与 GPU 配置。

### 镜像与网络服务

- 镜像库、ISO 上传、扫描、导入、校验与下载。
- 独立 TFTP 文件服务及客户端上传下载。
- DNS、SNTP、Syslog 服务配置与日志查看。

### GPU、压力测试与运维

- NVIDIA 与国产 GPU 驱动管理、安装任务和结果记录。
- CPU、内存、GPU、存储压力测试，工具源与结果模板管理。
- 操作系统配置中的 SSH/SFTP/agent 日志采集。
- 实施信息表、操作日志、用户与 SSO 设置。

## 常用命令

| 操作 | Windows | Linux |
|---|---|---|
| 后台启动 | `scripts\start.bat` | `./scripts/start.sh` |
| 前台启动 | `scripts\start.bat --foreground` | `./scripts/start.sh --foreground` |
| 停止 | `scripts\stop.bat` | `./scripts/stop.sh` |
| 重启 | `scripts\restart.bat` | `./scripts/restart.sh` |
| 构建前端 | `scripts\build-web.bat` | `./scripts/build-web.sh` |
| 测试 | `python -m pytest tests/ -q` | `python -m pytest tests/ -q` |
| 打包 | `scripts\package.bat` | `./scripts/package.sh` |

## 目录结构

```text
x_ibmc/
├── xibmc/             Python 后端
├── web-xibmc/         Vue 前端
├── tests/             pytest 测试
├── scripts/           启动、构建、打包与部署脚本
├── docs/              使用与维护文档
├── 接口文档/          厂商带外接口资料
├── tools_remote/      远程主机运维脚本
├── tools_system/      远程系统修复脚本
├── data/              运行数据，必须单独备份
├── logs/              运行日志
└── dist-package/      分发包输出
```

详细分类和模块职责见 [`docs/目录结构.md`](docs/目录结构.md)。

## 文档

- [`docs/使用手册.md`](docs/使用手册.md)：功能使用与常见问题。
- [`docs/启动手册.md`](docs/启动手册.md)：安装、启动、自启和部署。
- [`docs/部署文档.md`](docs/部署文档.md)：数据库说明、Windows/Linux 部署、备份恢复、升级与安全加固。
- [`docs/压力测试.md`](docs/压力测试.md)：压力测试功能。
- [`docs/日志拉取.md`](docs/日志拉取.md)：执行日志页内嵌的日志采集功能。
- [`docs/目录结构.md`](docs/目录结构.md)：项目结构与维护约定。

## 环境变量

常用变量包括 `XIBMC_HOST`、`XIBMC_PORT`、`XIBMC_DATA_DIR`、`XIBMC_ISO_DIR`、`XIBMC_WEB_DIST`、`XIBMC_SECRET`、`XIBMC_VERIFY_TLS` 和 `XIBMC_CONCURRENCY`。完整示例见 `.env.example`。

## 安全提示

控制台默认没有独立登录认证，请勿直接暴露到不可信网络。生产环境必须修改 `XIBMC_SECRET`，并妥善保管 `data/` 中的凭据与业务数据。
