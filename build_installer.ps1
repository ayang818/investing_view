param(
  [string]$Version = '1.0.0'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$appExe = Join-Path $root 'dist\DividendLedger\DividendLedger.exe'
if (-not (Test-Path $appExe)) { throw 'dist\DividendLedger\DividendLedger.exe not found. Run build_app.ps1 first.' }

$candidates = @(
  (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
  'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
  'C:\Program Files\Inno Setup 6\ISCC.exe'
)
$iscc = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw 'ISCC.exe (Inno Setup 6) not found. Install it with: winget install --id JRSoftware.InnoSetup -e --scope user' }

Write-Host "==> Building installer v$Version with $iscc" -ForegroundColor Cyan
& $iscc "/DMyAppVersion=$Version" (Join-Path $root 'installer\DividendLedger.iss')
if ($LASTEXITCODE -ne 0) { throw 'ISCC compile failed' }

$out = Join-Path $root "dist\release\DividendLedger-Setup-$Version.exe"
if (-not (Test-Path $out)) { throw "Installer not found: $out" }
$size = [math]::Round((Get-Item $out).Length / 1MB, 1)
Write-Host "==> Installer ready: $out ($size MB)" -ForegroundColor Green
