$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
& "$Root\.venv\Scripts\uvicorn.exe" --host 127.0.0.1 --port 4321 --proxy-headers --forwarded-allow-ips '*' server:app
