' ============================================================
' x_ibmc 静默启动（Windows，供计划任务/开机自启使用，不弹黑窗）
' ============================================================
Set WshShell = CreateObject("WScript.Shell")
strCurDir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = strCurDir
WshShell.Run """cmd.exe"" /c """ & strCurDir & "\run.bat""", 0, False
