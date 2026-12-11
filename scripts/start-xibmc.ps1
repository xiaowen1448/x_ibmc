# x_ibmc background starter (PowerShell)
# Usage: powershell -ExecutionPolicy Bypass -File start-xibmc.ps1 [port] [host]

param(
    [int]$Port = 8787,
    [string]$ListenAddress = ""
)

$projectRoot = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $projectRoot "logs"
if (-not (Test-Path $logDir)) {
    New-Item -ItemType Directory -Path $logDir | Out-Null
}

$logFile = Join-Path $logDir "xibmc_$Port.log"

# 前端产物：默认 web-xibmc 构建产物（Vue3 SPA）
if (-not $env:XIBMC_WEB_DIST) {
    $webDist = Join-Path $PSScriptRoot "..\web-xibmc\dist"
    if (Test-Path (Join-Path $webDist "index.html")) {
        $env:XIBMC_WEB_DIST = (Resolve-Path $webDist).Path
    }
}
$webDistLabel = if ($env:XIBMC_WEB_DIST) { $env:XIBMC_WEB_DIST } else { 'web-xibmc/dist (missing)' }
Write-Host "[PS] Web dist: $webDistLabel"

# Write startup log
Add-Content -Path $logFile -Value "[PS] Starting x_ibmc on port $Port at $(Get-Date)"

# Build arguments
$args = @("-m", "xibmc", "--port", "$Port")
if ($ListenAddress) {
    $args += @("--host", $ListenAddress)
}

# Start process hidden
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = "python"
$psi.Arguments = $args -join " "
$psi.WorkingDirectory = $projectRoot
$psi.WindowStyle = "Hidden"
$psi.UseShellExecute = $false
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.CreateNoWindow = $true

$process = [System.Diagnostics.Process]::Start($psi)

# Wait a bit for startup
Start-Sleep -Seconds 3

# Check if port is listening
$portCheck = netstat -ano | Select-String ":$Port .*LISTENING"
if ($portCheck) {
    Write-Host "[OK] x_ibmc started successfully on port $Port"
    Add-Content -Path $logFile -Value "[PS] Started successfully at $(Get-Date)"
} else {
    Write-Host "[WARN] Port $Port not listening yet, check log: $logFile"
    Add-Content -Path $logFile -Value "[PS] Warning: port not listening at $(Get-Date)"
}
