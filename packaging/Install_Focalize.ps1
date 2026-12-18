$ErrorActionPreference = "Stop"

$SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$InstallDir = Join-Path $env:LOCALAPPDATA "Programs\Focalize"
$ExePath = Join-Path $InstallDir "Focalize.exe"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Focalize Offline Windows Installer" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

$SrcNorm = [System.IO.Path]::GetFullPath($SourceDir).TrimEnd('\')
$DstNorm = [System.IO.Path]::GetFullPath($InstallDir).TrimEnd('\')

if ($SrcNorm -ne $DstNorm) {
    Write-Host "[1/3] Installing Focalize files to $InstallDir ..." -ForegroundColor Yellow
    if (Test-Path $InstallDir) {
        Remove-Item -Path $InstallDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    Copy-Item -Path (Join-Path $SourceDir "*") -Destination $InstallDir -Recurse -Force
} else {
    Write-Host "[1/3] Focalize files already in $InstallDir." -ForegroundColor Green
}

Write-Host "[2/3] Creating Desktop and Start Menu shortcuts ..." -ForegroundColor Yellow
$WshShell = New-Object -ComObject WScript.Shell
$DesktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "Focalize.lnk"
$StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
$StartLnk = Join-Path $StartMenuDir "Focalize.lnk"

foreach ($LnkPath in @($DesktopLnk, $StartLnk)) {
    $Shortcut = $WshShell.CreateShortcut($LnkPath)
    $Shortcut.TargetPath = $ExePath
    $Shortcut.WorkingDirectory = $InstallDir
    $Shortcut.Description = "Focalize - Local-First Email Intelligence"
    $Shortcut.Save()
}

Write-Host "[3/3] Checking & downloading local offline AI model (~2 GB one-time)..." -ForegroundColor Yellow
Write-Host "      (Skips automatically if model or local Ollama is already ready.)" -ForegroundColor DarkGray
& $ExePath --setup
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "Note: Model download did not complete right now (offline or interrupted)." -ForegroundColor Yellow
    Write-Host "      Focalize will still open cleanly and retry model setup automatically later." -ForegroundColor Yellow
} else {
    Write-Host ""
    Write-Host "Setup complete! Local AI model is ready for 100% offline use." -ForegroundColor Green
}

Write-Host ""
Write-Host "Installed! Launch Focalize from your Desktop shortcut anytime." -ForegroundColor Cyan
