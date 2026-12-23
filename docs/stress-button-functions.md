# 按钮功能配置

“配置”页面的“按钮功能配置”用于管理主机按钮脚本。原压力测试页面的“功能配置”入口已移除，
改为按测试主机页面上的按钮统一配置实现脚本。

| 按钮 | 自定义脚本生效方式 |
| --- | --- |
| 安装 | 替换内置源码编译安装，后台执行并记录日志 |
| 卸载 | 替换默认文件删除流程 |
| 检测 | 替换内置检测，退出码 0 为可用 |
| 停止（安装任务） | 内置停止前执行清理脚本 |
| 启动任务 | 内置可用性检查和启动前执行钩子，失败则阻止启动 |
| 停止任务 | 内置停止前执行清理钩子，失败则阻止停止 |

所有配置默认关闭，主机按钮继续使用内置流程。启用后对后续操作立即生效。
每个按钮可单独编辑 Bash 脚本、执行超时、启用状态，并可恢复默认配置。

## 占位符

所有脚本支持 `{host}`、`{port}`、`{username}`、`{tool}`、`{tool_id}`、`{source_id}`、
`{source_dir}`。卸载额外支持 `{paths}`；停止安装支持 `{job_id}`；启动和停止任务支持
`{run_id}`。占位符按 Shell 参数转义，避免主机名或路径中的空格破坏命令。

脚本通过 SSH 上传到目标机，以 root 或 sudo 执行。配置保存到控制台数据库，操作结果
写入操作日志。安装任务和启动 / 停止钩子的输出可在执行日志中查看。

## 接口

- `GET /api/stress/button-scripts`
- `PUT /api/stress/button-scripts/{action}`
- `POST /api/stress/button-scripts/{action}/reset`

`action` 取值为 `install`、`uninstall`、`check`、`stop_install`、`start`、`stop`。

## 验证

```powershell
python -m pytest tests/test_button_scripts.py tests/test_gpu_profiles.py -q
npm run typecheck --prefix web-xibmc
npm run build --prefix web-xibmc
```
