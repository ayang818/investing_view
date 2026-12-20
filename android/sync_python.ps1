# 把仓库根目录的 Python 服务与静态资源同步到 Android 工程的 Python 源目录
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$dest = Join-Path $root 'android\app\src\main\python'
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item (Join-Path $root 'server.py'), (Join-Path $root 'market.py') $dest -Force
$staticDest = Join-Path $dest 'static'
if (Test-Path $staticDest) { Remove-Item -Recurse -Force $staticDest }
Copy-Item (Join-Path $root 'static') $staticDest -Recurse -Force
Write-Host "已同步 Python 服务与 static/ 到 $dest"
