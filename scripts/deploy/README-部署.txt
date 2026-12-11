x_ibmc 分发包 · 部署说明
============================================================

一、这台机器需要什么
------------------------------------------------------------
- Python 3.10 或更高版本（https://www.python.org/downloads/ ）
  Windows 安装时务必勾选 "Add python.exe to PATH"。
- 能访问 PyPI（或已配置国内镜像源）。可选依赖装不上不影响运行。
- 不需要 Node、不需要 Go：前端产物与 Go PXE 引擎已打在包内。
- 用到 PXE 网络引导时，需要 root/管理员权限（DHCP 67 / TFTP 69 端口）。

二、安装并启动（一键）
------------------------------------------------------------
Windows:
    双击 install.bat              安装配置并启动
    install.bat --no-start        只安装配置，不启动
    install.bat service           安装并注册开机自启（计划任务）

Linux:
    ./install.sh
    需要开机自启时：sudo ./install.sh --service

安装脚本会依次：
    定位可用的 Python 3.10+（自动跳过微软商店占位程序）
    → 创建 .venv 虚拟环境
    → 安装依赖（默认源失败时自动改用清华镜像源重试一次）
    → 建 data/ logs/ 目录
    → 生成 xibmc.env 配置文件
    → 自动启用包内新版控制台界面（写入 XIBMC_WEB_DIST）
    → 自检模块与依赖是否可正常加载
    → 启动服务，最后打印访问地址与监听范围

启动后浏览器打开：
    http://127.0.0.1:8787/            本机
    http://<本机IP>:8787/             局域网（PXE / BMC 虚拟媒体需要）

说明：配置只在 xibmc.env 里改一处即可，程序启动时会自动加载它，
无需再手工设置系统环境变量。已存在的 xibmc.env 不会被覆盖。

三、日常启停
------------------------------------------------------------
Windows:  run.bat 启动（后台）   run.bat --foreground 前台看日志
          stop.bat 停止
Linux  :  ./run.sh                ./run.sh --foreground
          ./stop.sh

日志：logs/xibmc_<端口>.log
PID ：logs/xibmc_<端口>.pid（Linux）

四、改端口 / 监听地址
------------------------------------------------------------
编辑 xibmc.env：
    XIBMC_HOST=0.0.0.0      # 允许其他机器访问；只给本机用就写 127.0.0.1
    XIBMC_PORT=8787
改完执行 run.bat / ./run.sh 生效。

五、数据与升级
------------------------------------------------------------
- 所有运行数据在 data/（SQLite 库、ISO、驱动、日志拉取文件）。
  升级时保留 data/ 与 xibmc.env，只替换程序文件即可。
- 卸载：直接删除整个目录；注册过自启的先取消：
    Windows: schtasks /delete /tn "XibmcConsole" /f
    Linux  : systemctl disable --now xibmc

六、安全提醒
------------------------------------------------------------
控制台默认零鉴权，且默认监听 0.0.0.0。接口包含下电、删阵列、固件升级、
读取 SSH 明文口令等高危操作，请勿直接暴露到不可信网络。
只允许本机访问请把 xibmc.env 里 XIBMC_HOST 改成 127.0.0.1。
生产部署请修改 XIBMC_SECRET（凭据加密密钥），且改后不要再次变更。

七、常见问题
------------------------------------------------------------
1) install.bat 提示找不到 Python
   → 安装 Python 3.10+ 并勾选 "Add python.exe to PATH"，重开窗口再试。
2) Linux 创建虚拟环境失败
   → Debian/Ubuntu: sudo apt install python3-venv python3-pip
3) 端口被占用
   → 改 xibmc.env 里的 XIBMC_PORT，或先执行 stop.bat / ./stop.sh。
4) 依赖安装慢/失败
   → 换国内源，例如：
     .venv/bin/python -m pip install -r requirements.txt \
         -i https://pypi.tuna.tsinghua.edu.cn/simple
5) 页面打不开或没有界面
   → 包内 web-xibmc/dist 缺失；重新打包时先构建前端。
   → 或在 xibmc.env 里手工加一行 XIBMC_WEB_DIST=<包目录绝对路径>\web-xibmc\dist
6) install.bat 双击后闪退，或满屏 "'xxx' 不是内部或外部命令"
   → 说明 install.bat 被改存成了 UTF-8 编码。cmd 按 GBK 代码页解析，
     UTF-8 中文注释会让行偏移错位，整份脚本被截成碎片执行。
     重新运行 python scripts\package.py 生成即可（打包脚本会自动转成
     GBK + CRLF）；不要用文本编辑器另存为 UTF-8 后再放进分发包。
7) ./install.sh 报 "bad interpreter" 或 "\r: command not found"
   → .sh 文件带了 Windows 行尾（CRLF）。同样重新打包可修复
     （打包脚本会自动转成 LF）；或执行 sed -i 's/\r$//' install.sh
8) 安装后服务起不来 / 提示自检未通过
   → 看 logs\xibmc_<端口>.log 末尾的报错；run.bat 启动失败时会自动
     打印日志末尾 15 行。常见原因是 Python 版本过低或依赖没装全，
     重新运行 install.bat 即可（已装过的步骤会自动跳过）。
