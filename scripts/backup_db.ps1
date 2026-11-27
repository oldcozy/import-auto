# SQLite DB를 하루 한 번 backups\ 로 복사하고 14일치만 남긴다. 작업 스케줄러가 매일 실행한다(install_tasks.ps1).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$db = Join-Path $root "data\app.db"
if (-not (Test-Path $db)) { Write-Host "DB 파일이 없어요: $db"; exit 1 }
$dir = Join-Path $root "backups"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$target = Join-Path $dir ("app-" + (Get-Date -Format "yyyyMMdd-HHmm") + ".db")
# 쓰는 중에 복사해도 깨지지 않게 SQLite 백업 명령을 쓴다(컨테이너 안 Python)
docker compose -f (Join-Path $root "docker-compose.yml") exec -T backend python -c "import sqlite3; s=sqlite3.connect('/app/data/app.db'); d=sqlite3.connect('/app/data/backup-tmp.db'); s.backup(d); d.close(); s.close()"
Move-Item -Force (Join-Path $root "data\backup-tmp.db") $target
Get-ChildItem $dir -Filter "app-*.db" | Sort-Object Name -Descending | Select-Object -Skip 14 | Remove-Item -Force
Write-Host "백업했어요: $target"
