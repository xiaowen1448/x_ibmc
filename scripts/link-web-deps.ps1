param(
  [switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'

$base = 'D:\xiaowen_1448\x_ibmc\web-xibmc\node_modules'
$vben = 'D:\xiaowen_1448\vue-vben-admin'

# 包名 -> 在 vue-vben-admin 里的相对目录
$pkgs = [ordered]@{
  'access'     = 'packages\effects\access'
  'common-ui'  = 'packages\effects\common-ui'
  'hooks'      = 'packages\effects\hooks'
  'layouts'    = 'packages\effects\layouts'
  'plugins'    = 'packages\effects\plugins'
  'request'    = 'packages\effects\request'
  'constants'  = 'packages\constants'
  'icons'      = 'packages\icons'
  'locales'    = 'packages\locales'
  'preferences'= 'packages\preferences'
  'stores'     = 'packages\stores'
  'styles'     = 'packages\styles'
  'types'      = 'packages\types'
  'utils'      = 'packages\utils'
  'vite-config'= 'internal\vite-config'
  'tsconfig'   = 'internal\tsconfig'
}

$top = [ordered]@{
  'ant-design-vue' = 'node_modules\.pnpm\ant-design-vue@4.2.6_vue@3.5.34_typescript@6.0.3_\node_modules\ant-design-vue'
  'dayjs'          = 'node_modules\.pnpm\dayjs@1.11.20\node_modules\dayjs'
  'pinia'          = 'node_modules\.pnpm\pinia@3.0.4_typescript@6.0.3_vue@3.5.34_typescript@6.0.3_\node_modules\pinia'
  'vue'            = 'node_modules\.pnpm\vue@3.5.34_typescript@6.0.3\node_modules\vue'
  'vue-router'     = 'node_modules\.pnpm\vue-router@5.0.7_@vue+compi_f357d1e940226713debf99bc42fbe5c2\node_modules\vue-router'
  'vite'           = 'node_modules\vite'
}

function Test-Link([string]$link, [string]$probe) {
  if (-not (Test-Path -LiteralPath $link)) { return $false }
  if (-not [string]::IsNullOrEmpty($probe)) {
    return (Test-Path -LiteralPath (Join-Path $link $probe))
  }
  return $true
}

$ok = 0
$bad = 0

New-Item -ItemType Directory -Force -Path (Join-Path $base '@vben') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $base '@vueuse') | Out-Null

foreach ($k in $pkgs.Keys) {
  $link = Join-Path $base "@vben\$k"
  $target = Join-Path $vben $pkgs[$k]
  if ($CheckOnly) {
    if (Test-Link $link 'package.json') { $ok++ } else { $bad++; Write-Output "BAD @vben/$k -> $target" }
    continue
  }
  if (Test-Path -LiteralPath $link) { Remove-Item -LiteralPath $link -Force -Recurse }
  New-Item -ItemType SymbolicLink -Path $link -Target $target | Out-Null
  if (Test-Path -LiteralPath (Join-Path $link 'package.json')) { $ok++ } else { $bad++; Write-Output "BAD @vben/$k -> $target" }
}

$vueuseTarget = Join-Path $vben 'node_modules\.pnpm\@vueuse+core@14.3.0_vue@3.5.34_typescript@6.0.3_\node_modules\@vueuse\core'
$link = Join-Path $base '@vueuse\core'
if ($CheckOnly) {
  if (Test-Link $link 'package.json') { $ok++ } else { $bad++; Write-Output "BAD @vueuse/core" }
} else {
  if (Test-Path -LiteralPath $link) { Remove-Item -LiteralPath $link -Force -Recurse }
  New-Item -ItemType SymbolicLink -Path $link -Target $vueuseTarget | Out-Null
  if (Test-Path -LiteralPath (Join-Path $link 'package.json')) { $ok++ } else { $bad++; Write-Output "BAD @vueuse/core" }
}

foreach ($k in $top.Keys) {
  $link = Join-Path $base $k
  $target = Join-Path $vben $top[$k]
  if ($CheckOnly) {
    if (Test-Link $link 'package.json') { $ok++ } else { $bad++; Write-Output "BAD $k -> $target" }
    continue
  }
  if (Test-Path -LiteralPath $link) { Remove-Item -LiteralPath $link -Force -Recurse }
  New-Item -ItemType SymbolicLink -Path $link -Target $target | Out-Null
  if (Test-Path -LiteralPath (Join-Path $link 'package.json')) { $ok++ } else { $bad++; Write-Output "BAD $k -> $target" }
}

if ($CheckOnly) {
  if ($bad -gt 0) { Write-Output "links ok=$ok bad=$bad"; exit 1 }
  Write-Output "links ok=$ok bad=$bad"
  exit 0
}

Write-Output "links ok=$ok bad=$bad"
if ($bad -gt 0) { exit 1 }
