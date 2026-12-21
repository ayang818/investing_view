param(
  [switch]$Install
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

Write-Host '==> 使用 PyInstaller 打包桌面版...' -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean --onedir --windowed `
  --name DividendLedger `
  --icon "$root\assets\app.ico" `
  --add-data "$root\static;static" `
  --add-data "$root\assets;assets" `
  --paths "$root" `
  --hidden-import ocr_holdings --hidden-import market --hidden-import server --hidden-import bottle `
  --hidden-import webview.platforms.edgechromium --hidden-import webview.platforms.winforms `
  --collect-all rapidocr_onnxruntime `
  --collect-data certifi `
  --exclude-module tkinter --exclude-module matplotlib --exclude-module PyQt5 --exclude-module PyQt6 --exclude-module PySide6 `
  --exclude-module webview.platforms.qt --exclude-module webview.platforms.gtk --exclude-module webview.platforms.cef --exclude-module webview.platforms.cocoa `
  --specpath "$root\build" --workpath "$root\build\work" --distpath "$root\dist" `
  "$root\desktop.py"
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 打包失败' }

$dist = Join-Path $root 'dist\DividendLedger'
if (-not (Test-Path (Join-Path $dist 'DividendLedger.exe'))) { throw '未找到打包产物 DividendLedger.exe' }
Write-Host "==> 打包完成: $dist" -ForegroundColor Green

if ($Install) {
  $target = Join-Path $env:LOCALAPPDATA 'Programs\DividendLedger'
  Write-Host "==> 安装到: $target" -ForegroundColor Cyan
  New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
  robocopy $dist $target /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
  if ($LASTEXITCODE -ge 8) { throw "复制安装文件失败 (robocopy $LASTEXITCODE)" }

  $exe = Join-Path $target 'DividendLedger.exe'
  $shell = New-Object -ComObject WScript.Shell
  $desktop = [Environment]::GetFolderPath('Desktop')
  $startMenu = [Environment]::GetFolderPath('Programs')
  foreach ($dir in @($desktop, $startMenu)) {
    $lnkPath = Join-Path $dir '股息簿.lnk'
    $lnk = $shell.CreateShortcut($lnkPath)
    $lnk.TargetPath = $exe
    $lnk.WorkingDirectory = $target
    $lnk.IconLocation = "$exe,0"
    $lnk.Description = '股息簿 · 年度股息计算器'
    $lnk.Save()
    Write-Host "==> 已创建快捷方式: $lnkPath" -ForegroundColor Green
  }
}
