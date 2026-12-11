' x_ibmc background starter (VBScript)
' Usage: cscript //nologo start-xibmc.vbs [port] [host]

Dim port, host, shell, logDir, logFile, pythonCmd

port = 8787
host = ""

Set shell = CreateObject("WScript.Shell")

' Get arguments
If WScript.Arguments.Count >= 1 Then port = WScript.Arguments(0)
If WScript.Arguments.Count >= 2 Then host = WScript.Arguments(1)

' Setup paths
Dim fso, scriptDir, projectDir
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
projectDir = fso.GetParentFolderName(scriptDir)
logDir = projectDir & "\logs"

If Not fso.FolderExists(logDir) Then
    fso.CreateFolder(logDir)
End If

logFile = logDir & "\xibmc_" & port & ".log"

' Write startup log
Dim log
Set log = fso.OpenTextFile(logFile, 8, True)
log.WriteLine("[VBS] Starting x_ibmc on port " & port & " at " & Now())
log.Close

' Find python executable
pythonCmd = "python"
If fso.FileExists(scriptDir & "\pythonw.exe") Then
    pythonCmd = scriptDir & "\pythonw.exe"
Else
    ' Try common locations
    Dim pythonPaths
    pythonPaths = Array( _
        "C:\Users\wx\AppData\Local\Programs\Python\Python313\pythonw.exe", _
        "C:\Python313\pythonw.exe", _
        "C:\Python39\pythonw.exe", _
        "pythonw.exe" _
    )
    
    Dim p
    For Each p In pythonPaths
        If fso.FileExists(p) Then
            pythonCmd = p
            Exit For
        End If
    Next
End If

' Build command
Dim cmd
If host = "" Then
    cmd = pythonCmd & " -m xibmc --port " & port
Else
    cmd = pythonCmd & " -m xibmc --host " & host & " --port " & port
End If

' Run hidden (0 = hidden, False = don't wait for completion)
' Change directory first
shell.CurrentDirectory = projectDir
shell.Run cmd, 0, False

WScript.Sleep 3000

' Verify startup
Dim netstatOut, exec
Set exec = shell.Exec("netstat -ano | findstr "":"" & port & "" "" & findstr LISTENING")
netstatOut = exec.StdOut.ReadAll

If InStr(netstatOut, "LISTENING") > 0 Then
    WScript.Echo "[OK] x_ibmc started successfully on port " & port
    Set log = fso.OpenTextFile(logFile, 8, True)
    log.WriteLine("[VBS] Started successfully at " & Now())
    log.Close
Else
    WScript.Echo "[WARN] Port " & port & " not listening yet, check log: " & logFile
    Set log = fso.OpenTextFile(logFile, 8, True)
    log.WriteLine("[VBS] Warning: port not listening at " & Now())
    log.Close
End If
