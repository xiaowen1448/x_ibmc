# 构建 Go PXE 引擎（netboot）
#
# PXE 网络层（DHCP/ProxyDHCP + TFTP + HTTP Boot + SMB）由 Go 二进制承担，
# 源码在仓库 _netboot_ref/。构建产物 _netboot_ref/bin/netboot.exe 由
# xibmc/pxe_local/go_backend.py 托管，Python 侧通过 /api/pxe-local/go/* 透传。
#
# 用法：
#   scripts\build-go.bat            构建
#   scripts\build-go.bat --check    只检查环境与产物

@echo off
setlocal
cd /d "%~dp0.."
python tools_pxe\build_netboot.py %*
exit /b %errorlevel%
