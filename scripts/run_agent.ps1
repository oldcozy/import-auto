# 연결기를 켜 두고, 꺼지면 30초 뒤 다시 켠다. 작업 스케줄러가 Windows 로그인 때 실행한다(install_tasks.ps1).
param([string]$Python = "")
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
if (-not $Python) {
    $venv = Join-Path $root ".venv\Scripts\python.exe"
    $Python = if (Test-Path $venv) { $venv } else { "python" }
}
$logDir = Join-Path $env:LOCALAPPDATA "import-auto"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir "agent.log"
$env:AGENT_SERVER = if ($env:AGENT_SERVER) { $env:AGENT_SERVER } else { "http://localhost:8100" }
$env:PYTHONUTF8 = "1"
while ($true) {
    "$(Get-Date -Format s) 연결기 시작" | Out-File -FilePath $log -Append -Encoding utf8
    & $Python (Join-Path $root "scripts\agent.py") serve *>> $log
    "$(Get-Date -Format s) 연결기 꺼짐(코드 $LASTEXITCODE), 30초 뒤 다시 켬" | Out-File -FilePath $log -Append -Encoding utf8
    Start-Sleep -Seconds 30
}
