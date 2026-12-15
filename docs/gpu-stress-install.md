# 压力测试主机：NVIDIA 驱动与 CUDA 安装

当前 GPU 页面仅展示版本组合表格、系统适配、GPU 型号、本地包检测和联网下载。
本地导入与一键安装接口仍保留，但不在该页面展示入口。

## 入口

压力测试 → “GPU 驱动 / CUDA”标签页直接展示兼容组合表格。页面顶部或主机行的
“GPU 驱动 / CUDA 安装”按钮也会进入该页面。关联主机和启用标记保存在主机档案中，
只对 Linux SSH 主机开放。

## 版本配置

内置组合：

| NVIDIA 驱动 | CUDA Toolkit | CUDA 最低驱动 | 参考 |
| --- | --- | --- | --- |
| 570.148.08 | 12.8 | 525.60.13 | `host_10.40` 麒麟 L20；`host_1.4` CUDA 12.8 |
| 580.167.08 | 13.0 | 580.65.06 | 本地 580 驱动包；CUDA 13.0 组合待目标机验证 |
| 550.54.15 | 12.4 | 550.54.15 | 兼容组合，待目标机验证 |

版本配置页展示按章节整理的安装流程、参考脚本和测试项目。用户可以新增驱动版本、
CUDA 版本、最低驱动、CPU 架构和两个 HTTPS 下载地址。安装前会校验架构、安装包类型、
文件名中的版本与配置是否一致。

表格展示每种组合适配的 GPU 型号、当前系统版本下的适配状态、驱动和 CUDA 本地包
检测结果。系统版本下拉支持 Ubuntu 22.04、Ubuntu 24.04、Kylin V10 SP3、RHEL 9 和
通用 Linux；未标注适配的系统版本不能发起下载。

## 安装包来源

- **联网下载**：后台下载 NVIDIA `.run` 驱动和 CUDA Toolkit `.run`，显示进度并持久化记录。
- **本地目录**：添加服务器上的安装包目录并递归扫描 `.run` 文件。
- **本地导入**：输入 `.run` 文件完整路径，将其加入受管目录。
- **浏览器上传**：分块写入控制台本地仓库，避免将大型安装包整体读入内存。

默认本地仓库为 `data/gpu_packages`。参考项目的驱动目录可直接添加：

```text
D:\xiaowen_1448\gpu-install-linux\packages\nvidia
```

## 一键安装

安装步骤为：连接与预检 → NVIDIA 驱动 → CUDA Toolkit → 版本验证。
驱动阶段安装 GCC / DKMS / 内核头文件、禁用 nouveau、更新 initramfs、停止桌面服务、
静默安装驱动、加载模块并配置 `nvidia-drm modeset=0`，随后通过 EXIT trap 恢复桌面。
CUDA 阶段安装到 `/usr/local/cuda-<version>`，更新 `/usr/local/cuda` 和 profile 环境变量。

“安装完成后重启”默认关闭。如果目标机正在使用 nouveau 或替换运行中的驱动，勾选此项；
也可安装完成后手动重启。重启不会自动等待 SSH 恢复，需重新登录测试主机。

## 记录与接口

安装和下载记录持久化保存，重启服务后中断的任务会标记为失败。每条记录包含步骤状态、
时间、进度、日志和错误；安装成功后写入主机 `tools.gpu_environment`。

接口前缀为 `/api/stress`：

- `GET/POST /gpu/profiles`
- `GET /gpu/packages`，`POST /gpu/packages/import`、`directory`、`upload`
- `POST /gpu/download`
- `POST /hosts/{host_id}/gpu-install`
- `GET /gpu/jobs`，`GET /gpu/jobs/{job_id}`

## 验证

```powershell
python -m pytest tests/test_gpu_profiles.py tests/test_stress_runtime.py -q
npm run typecheck --prefix web-xibmc
npm run build --prefix web-xibmc
```
