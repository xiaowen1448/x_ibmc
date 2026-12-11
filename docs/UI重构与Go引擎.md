# UI 重构与 Go PXE 引擎接入

> 对应实施方案：`C:\Users\wx\.stepcode\plans\session-01a1a4ea-9e26-789b-8c81-be97c80a928c.md`
> 本文记录**已落地**的改动、新架构的运行方式，以及回滚手段。

---

## 一、改了什么

| 层 | 语言 | 改动 |
|---|---|---|
| 前端 | TypeScript + Vue3 | 旧版原生 `web/index.html` + 17 个 JS 文件（约 1600 行 HTML / 300KB JS）**全部**替换为 `web-xibmc/` 下的 Vue3 SPA 应用 |
| 控制台 / 业务 API | Python（FastAPI） | 236 个接口契约不变；新增 PXE 后端切换与 Go 透传端点 |
| PXE 网络引擎 | Go | 新增 `netboot` 二进制（源码 `_netboot_ref/`）作为 DHCP/ProxyDHCP + TFTP + HTTP Boot + SMB 的承载；Python 只托管进程并调用其 `/api/v1` |

**没有引入** Node 中间层，没有改动后端业务逻辑，也没有使用 Go 自带的 Vue 面板（它的 UI 正是被替换的对象）。

---

## 二、新架构

```
浏览器 → http://<host>:8787/
  └── web-xibmc SPA（web-xibmc/dist，hash 路由，FastAPI 直接 serve）
        └── /api/*  → Python 控制台（BMC/装机/任务/日志/测试/GPU）
                        └── PXE 后端三选一（settings: pxe_local.backend）
                              ├── local   Python 进程内 DHCP/TFTP（原有）
                              ├── remote  SSH 编排 dnsmasq/tftpd-hpa/apache2（原有）
                              └── go      netboot 二进制（新增）
```

### 2.1 Python 与 Go 的分工

| 能力 | 归属 | 说明 |
|---|---|---|
| 资产台账、ISO 目录、菜单模板、机器档案、无人值守渲染、任务队列 | **Python** | 「大脑」，全部接口仍在 `/api` |
| DHCP / ProxyDHCP、TFTP、HTTP Boot、SMB、固件下载 | **Go** | 「网络引擎」，由 netboot 承担 |
| 进程托管、配置下发、状态/日志/租约读取 | **Python** | 经 `xibmc/pxe_local/go_backend.py` |

### 2.2 协作方式（关键设计）

1. **共享数据目录**：Go 的 `tftp.root` / `httpboot.root` 直接指向 x_ibmc 的
   `data/pxe/tftpboot` 与 `data/pxe/images`。Python 把渲染好的 kickstart /
   autoinstall / iPXE 菜单写进这些目录，Go 负责发给客户端——两边不需要 RPC 同步文件内容。
2. **管理通道**：netboot 管理端只绑 `127.0.0.1:9777`，外部一律经
   `POST/GET /api/pxe-local/go/*` 代理，避免把 Go 的 `/api/v1` 暴露到带外网。
3. **会话**：管理员口令由 `XIBMC_SECRET` **确定性推导**（不落库），
   因此 Go 数据目录或 settings 任意一边丢失都能自动恢复，不会把使用者锁在门外。

---

## 三、前端工程

### 3.1 位置与命令

仓库：`D:/xiaowen_1448/x_ibmc`，应用：`web-xibmc/`（源码已并入本项目）。
它通过 `web-xibmc/node_modules` 下的符号链接复用
`D:/xiaowen_1448/vue-vben-admin` 的 `@vben/*` 包与 `.pnpm` 存储——
那个仓库保持原样，本项目不往里面写任何文件。

```bash
cd D:/xiaowen_1448/x_ibmc

scripts\build-web.bat                        # 构建，产物 web-xibmc/dist（hash 路由 + gzip）
cd web-xibmc && npm run dev                  # 开发服务器，端口 5666，/api 代理到 127.0.0.1:8787
cd web-xibmc && npm run typecheck
```

> 符号链接失效（例如 vue-vben-admin 重装依赖导致 `.pnpm/<hash>` 目录名变化）时：
> `powershell -ExecutionPolicy Bypass -File scripts\link-web-deps.ps1`

### 3.2 菜单（完全沿用旧版）

| 菜单 | 路由 | 页面 |
|---|---|---|
| 总览 | `/xibmc/overview` | `src/views/xibmc/overview/index.vue` |
| 任务 | `/xibmc/tasks` | `src/views/xibmc/tasks/index.vue` |
| 配置 | `/xibmc/config` | `src/views/xibmc/config/index.vue` |
| 默认密码 | `/xibmc/cred` | `src/views/xibmc/cred/index.vue` |
| PXE服务端 | `/xibmc/pxe` | 父级，二级菜单见下 |
| ├ PXE 服务 | `/xibmc/pxe/service` | `src/views/xibmc/pxe/service/index.vue` |
| ├ 启动菜单 | `/xibmc/pxe/menu` | `src/views/xibmc/pxe/menu/index.vue` |
| └ 客户端与监控 | `/xibmc/pxe/clients` | `src/views/xibmc/pxe/clients/index.vue` |
| 记录 | `/xibmc/records` | `src/views/xibmc/records/index.vue` |
| 日志拉取 | `/xibmc/logpull` | `src/views/xibmc/logpull/index.vue` |
| 接口测试 | `/xibmc/apitest` | `src/views/xibmc/apitest/index.vue` |
| GPU驱动 | `/xibmc/gpu` | `src/views/xibmc/gpu/index.vue` |

旧版「PXE服务端」页内的「本机 / 远程」模式 chips 在此展开为二级菜单，语义不变。

### 3.3 装机方案（按镜像版本组织分区 / 密码 / 网络）

分区定义、用户密码、安装脚本预览、RAID %pre 预览都在**配置 → 装机方案**维护，
一条方案声明适用的 `os_type`（+ 可选 `version`）。

```
web-xibmc/src/
├── api/core/installPlans.ts        方案 CRUD + 预览接口
├── views/xibmc/config/install-plans-card.vue   方案列表 + 编辑器
├── views/xibmc/pxe/service/image-plan-card.vue 镜像版本 → 方案绑定
└── views/xibmc/shared/
    ├── PartitionEditor.vue         分区定义编辑器
    ├── RaidPreForm.vue              RAID %pre 表单 + 预览
    └── ScriptPreview.vue            安装脚本预览 / 写入 / 下载
```

后端：

```
xibmc/storage.py                   pxe_install_plans 表 + CRUD
xibmc/pxe_local/install_plans.py   normalize_os_type / resolve / effective
xibmc/pxe_local/profiles.py        MachineProfile 接入方案
xibmc/api/routes/pxe_provision.py  9 个 /pxe-local/install-plans* 端点
```

装机时的方案解析顺序：页面绑定 → 版本精确匹配 → 该系统通用 → 默认方案 →
全局默认值（`pxe_provision.*` settings）。**没建任何方案时行为与以前完全一致**，
`tests/test_install_plans.py` 里有专门的回归用例守着这条。

### 3.4 目录约定

```
web-xibmc/src/
├── api/core/<模块>.ts     # 按业务域拆分的接口层（bmcs/tasks/settings/pxeLocal/…）
├── api/download.ts        # xlsx / zip 二进制下载（读 FastAPI 的 detail 错误体）
├── api/upload.ts          # ISO / 安装源 / 档案导入（带进度）
├── composables/           # usePolling（统一旧版 5 处轮询）、useLogStream（终端日志）
├── views/xibmc/shared/    # StatusTag / JsonPreview / CopyText / LogPanel / confirm.ts
└── views/xibmc/<模块>/    # 业务页面
```

新增接口时：在 `src/api/core/<模块>.ts` 加函数 → `src/api/core/index.ts` 导出。
组件一律显式 `import { Button, ... } from 'ant-design-vue'`（本项目未配自动注册）。

**表格列宽踩坑**：ant-design-vue 的 `<Table>` 一旦设了 `:scroll="{ x: N }"` 就是
`table-layout: fixed`，只认 `width`。写 `minWidth` 的列会被挤到 ~20px，
长文本竖着排把行高撑到上千像素、整页错乱。弹性列一律写 `width` + `ellipsis: true`
（vxe-grid 的列相反，用 `minWidth`）。

改完前端后验证：

```bat
scripts\build-web.bat
node scripts\verify-pages.cjs   REM 需要 NODE_PATH 指向含 playwright 的 node_modules
```

---

## 四、Go 引擎

### 4.1 构建

```bash
cd D:/xiaowen_1448/x_ibmc
python tools_pxe/build_netboot.py            # 构建
python tools_pxe/build_netboot.py --check    # 只检查环境与产物
scripts\build-go.bat                         # Windows 包装
scripts/build-go.sh                          # Linux 包装
```

产物：`_netboot_ref/bin/netboot.exe`（约 26MB，`-trimpath -ldflags "-s -w"`）。

> `_netboot_ref/internal/web/dist/` 是一个**占位目录**：上游 `router.go` 有
> `//go:embed dist/*`，缺目录会导致 `go build` 失败。占位 `index.html` 只用于
> 满足编译，访问 Go 管理端口根路径时会提示回到 x_ibmc 控制台。
> 上游 `_netboot_ref` 的 Go 源码本身**未做任何修改**，便于后续对比升级。

### 4.2 切换后端

页面：「PXE服务端 → PXE 服务」页顶部的后端选择，或直接调接口：

```bash
curl -X POST http://127.0.0.1:8787/api/pxe-local/backend \
     -H 'Content-Type: application/json' -d '{"kind":"go"}'
# kind ∈ local | remote | go
```

切换时会**停掉旧后端、拉起新后端**（67/69/4011 端口不能共存）。
二进制缺失时返回 400 并提示构建命令，不会静默失败。

### 4.3 新增配置项（`xibmc/config.py`）

| 变量 | 默认 | 说明 |
|---|---|---|
| `XIBMC_GO_PXE_SRC` | `_netboot_ref/` | Go 源码目录 |
| `XIBMC_GO_PXE_BIN` | `_netboot_ref/bin/netboot[.exe]` | 二进制路径 |
| `XIBMC_GO_PXE_HOST` | `127.0.0.1` | 管理端监听（仅回环） |
| `XIBMC_GO_PXE_PORT` | `9777` | 管理端端口 |
| `XIBMC_GO_PXE_DATA_DIR` | `data/pxe` | Go 的 sqlite / 日志目录 |
| `XIBMC_GO_PXE_HTTP_PORT` | `8788` | HTTP Boot 端口 |
| `XIBMC_GO_PXE_START_TIMEOUT` | `20` | 启动探活超时（秒） |

### 4.4 能力差异（UI 已按 `kind` 区分展示）

| 能力 | local | remote | go |
|---|---|---|---|
| DHCP / TFTP / HTTP Boot | ✅ 进程内 | ✅ 远端服务 | ✅ Go 二进制 |
| TFTP 传输明细（带宽/速率/进行中） | ✅ | ❌ | ❌（Go 无进程内明细，页面标注说明） |
| ISO 目录 / 菜单模板 / 机器档案 | ✅ | 部分 | ✅（Python 侧不变，写共享目录） |
| 引导固件下载 | ✅ | ✅ | ✅（经 Go firmware 目录） |

---

## 五、部署切换

`scripts/start.bat` / `start.sh` / `start-xibmc.ps1` 会始终把
`XIBMC_WEB_DIST` 指向 `web-xibmc/dist`；旧版原生 `web/` 已移除，
dist 缺失时启动直接报错，不再回退。

**指定自定义产物**：设置 `XIBMC_WEB_DIST=<目录>`（优先级最高）。

### 5.1 一键启停脚本

| 脚本 | 作用 |
|---|---|
| `scripts/start-all.bat` / `start-all.sh` | 检查 Python / 前端产物 / Go 二进制 → 按需构建 → 停旧实例 → 启动 |
| `scripts/stop.bat` / `stop.sh` | 停控制台 **+ 停 Go 引擎子进程** |
| `tools_pxe/stop_go_engine.py` | 单独停 Go 引擎；`--status` 只看状态 |

`start-all` 的参数：`--build-frontend` / `--build-go` / `--build-all` / `--foreground`。

> **为什么 stop 要单独处理 Go 引擎**：`netboot` 是 Python 拉起的子进程，
> `taskkill /F` 强杀控制台不会走到 `GoPXEBackend.stop()`，netboot 会变成
> 孤儿进程继续占着 67/69/4011/8788，下次启动就报端口占用。
> `stop_go_engine.py` 先读 settings 里的 `pxe_local.go_pid` 优雅结束，
> 失败再强杀；PID 丢失时用 psutil 按二进制路径反查，避免误杀同名进程。


---

## 六、验证结果

| 检查 | 命令 | 结果 |
|---|---|---|
| 前端类型检查 | `cd web-xibmc && npm run typecheck` | 通过（0 error） |
| 前端构建 | `scripts\build-web.bat` | 通过 |
| Python 回归 | `python -m pytest tests/ -q` | **327 passed, 1 skipped** |
| 装机方案回归 | `python -m pytest tests/test_install_plans.py -q` | **24 passed** |
| Go 构建 | `go build -trimpath -ldflags "-s -w" -o bin/netboot.exe ./cmd/pxe` | 通过（26.5MB） |
| Go 引擎冒烟 | 真实二进制启动 → setup/login → 配置同步 → 启停 → 日志/租约/菜单 | 全部通过 |

Go 冒烟实测输出（节选）：

```
services: {"dhcp":"running","httpboot":"running","proxy_dhcp":"running","tftp":"running"}
tftp.root:    D:\xiaowen_1448\x_ibmc\data\pxe\tftpboot
httpboot:     127.0.0.1:8788 -> D:\xiaowen_1448\x_ibmc\data\pxe\images
dhcp:         dhcp 192.168.142.100 - 192.168.142.126 dns: ['192.168.142.2']
boot_files:   {"bios":"undionly.kpxe","uefi_x64":"ipxe-x86_64.efi","uefi_arm64":"ipxe-arm64.efi"}
```

---

## 七、新增 / 修改的文件

### Python（`D:/xiaowen_1448/x_ibmc`）

| 文件 | 说明 |
|---|---|
| `xibmc/storage.py` | **新增** `pxe_install_plans` 表与 CRUD |
| `xibmc/pxe_local/install_plans.py` | **新增**：方案归一化 / 解析 / 合并 |
| `xibmc/pxe_local/profiles.py` | **修改**：`MachineProfile` 接入方案 |
| `xibmc/api/routes/pxe_provision.py` | **修改**：9 个 install-plans 端点 + 脚本预览支持 `plan_id` |
| `xibmc/config.py` | 新增 `GO_PXE_*` 配置块 |
| `xibmc/pxe_local/go_client.py` | **新增**：netboot `/api/v1` 客户端（setup/login/会话复用/信封解包） |
| `xibmc/pxe_local/go_backend.py` | **新增**：`GoPXEBackend`，实现 `PXEBackend` Protocol + 子进程托管 + 配置同步 |
| `xibmc/pxe_local/backend.py` | 注册 `BACKEND_GO`；`set_backend()` 切换时自动停旧起新 |
| `xibmc/api/app.py` | `_restore_local_pxe()` 支持按后端类型自动恢复（含 go） |
| `xibmc/api/routes/local_pxe.py` | 新增 `/pxe-local/backends`、`/backend`、`/go/{status,config,logs,clients,files,firmware}` |
| `tools_pxe/build_netboot.py` | **新增**：Go 构建脚本 |
| `tests/test_go_pxe_backend.py` | **新增**：14 条，覆盖启动全流程 / 降级路径 / 配置同步 / 菜单 |
| `tests/test_go_pxe_api.py` | **新增**：14 条，覆盖后端切换与 Go 透传端点 |

### 前端（`D:/xiaowen_1448/x_ibmc/web-xibmc`）

`src/api/core/*.ts`（13 个模块，含 `installPlans.ts`）、`src/api/{download,upload}.ts`、
`src/composables/{usePolling,useLogStream}.ts`、
`src/views/xibmc/**`（9 个菜单页 + 5 个弹窗/子卡 + 8 个共享组件，新增 `PartitionEditor` / `RaidPreForm` / `ScriptPreview` 与 `config/install-plans-card.vue`）、
`src/router/routes/modules/xibmc.ts`、`src/router/routes/core.ts`、
`src/locales/langs/*/page.json`。

### Go（`_netboot_ref`）

仅新增 `internal/web/dist/{index.html,README.md}` 占位（满足 `//go:embed`），
**未修改任何 `.go` 源码**。

---

## 八、遗留事项

1. 旧版 `web/` 目录按方案保留一个版本周期，验证无误后由需求方确认再删。
2. Go 侧「设为默认 ISO」「客户端分组」等能力未做双向同步（Python 侧菜单模板/
   客户端注册表仍是唯一事实源）；如需在 Go 面板操作，注意可能与 Python 覆盖。
3. 后端仍是零鉴权 + 默认可能 `0.0.0.0` 监听，破坏性操作只有应用层确认。
   本次未改安全模型（超出范围），风险依旧存在。
