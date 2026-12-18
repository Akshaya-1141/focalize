$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    throw "Missing .venv. Create it and pip install -r requirements.txt first."
}

$HasPyInstaller = & $VenvPy -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    & $VenvPy -m pip install -q "pyinstaller>=6.0" tzdata pywin32
}

$Ui = Join-Path $Root "ui"
if (Get-Command npm -ErrorAction SilentlyContinue) {
    Push-Location $Ui
    npm run build
    Pop-Location
}

$DistDir = Join-Path $Root "dist"
$WorkDir = Join-Path $Root "build"
$Spec = Join-Path $Root "packaging\focalize.spec"

& $VenvPy -m PyInstaller --noconfirm --clean --distpath $DistDir --workpath $WorkDir $Spec
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit $LASTEXITCODE"
}

$AppDir = Join-Path $DistDir "Focalize"
Copy-Item (Join-Path $Root "packaging\README-WINDOWS.txt") (Join-Path $AppDir "README.txt") -Force
Copy-Item (Join-Path $Root "packaging\Install_Focalize.ps1") (Join-Path $AppDir "Install_Focalize.ps1") -Force
Copy-Item (Join-Path $Root "packaging\Install_Focalize.bat") (Join-Path $AppDir "Install_Focalize.bat") -Force

$Zip = Join-Path $DistDir "Focalize-windows.zip"
if (Test-Path $Zip) { Remove-Item $Zip -Force }
Compress-Archive -Path $AppDir -DestinationPath $Zip -CompressionLevel Optimal

$Exe = Join-Path $AppDir "Focalize.exe"
Get-Item $Exe, $Zip | Select-Object FullName, Length, LastWriteTime
