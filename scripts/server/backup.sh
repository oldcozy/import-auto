#!/bin/sh
# 루다 SQLite DB를 백업한다(서버 노트북 WSL). 쓰는 중에도 깨지지 않게 SQLite 백업 명령을 쓴다.
# 백업 위치: 저장소의 backups/ (D:\prod\app\import-auto\backups, 사진 보호 규칙상 D:\prod 안). 14일치만 남긴다.
set -e
cd "$(dirname "$0")/../.."
mkdir -p backups
name="app-$(date +%Y%m%d-%H%M).db"
docker compose exec -T backend python -c "import sqlite3; s=sqlite3.connect('/app/data/app.db'); d=sqlite3.connect('/app/data/backup-tmp.db'); s.backup(d); d.close(); s.close()"
docker compose cp backend:/app/data/backup-tmp.db "backups/$name"
docker compose exec -T backend rm -f /app/data/backup-tmp.db
ls -1t backups/app-*.db | tail -n +15 | while read f; do rm -f -- "$f"; done
echo "백업했어요: backups/$name"
