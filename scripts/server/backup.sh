#!/bin/sh
# 루다 SQLite DB를 백업한다(서버 노트북 WSL). 쓰는 중에도 깨지지 않게 SQLite 백업 명령을 쓴다.
# 백업 위치: 저장소의 backups/ (D:\prod\ruda\backups, 사진 보호 규칙상 D:\prod 안). 최근 14개만 남긴다.
# 복사한 파일이 온전하고 계정(users)이 있을 때만 백업으로 남기고, 성공 시각을 /app/data/last_backup.json에 적는다
# (app/backup_check.py가 읽어 48시간 넘게 성공이 없으면 관리자에게 알린다). 되살리기는 docs/DEPLOY.md.
set -e
cd "$(dirname "$0")/../.."
mkdir -p backups
name="app-$(date +%Y%m%d-%H%M).db"
# 다 확인할 때까지는 app-*.db에 안 걸리는 이름으로 둔다(실패해도 옛 백업은 그대로)
part="backups/$name.part"

remove_tmp() {
  docker compose exec -T backend rm -f /app/data/backup-tmp.db /app/data/backup-tmp.db-journal /app/data/last_backup.json.tmp
}
cleanup() {
  rm -f -- "$part"
  remove_tmp >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

# 지난번에 남은 깨진 임시 파일이 있으면 백업이 계속 실패하므로 먼저 지운다
remove_tmp
docker compose exec -T backend python -c "import sqlite3; s=sqlite3.connect('/app/data/app.db'); d=sqlite3.connect('/app/data/backup-tmp.db'); s.backup(d); d.close(); s.close()"
docker compose cp backend:/app/data/backup-tmp.db "$part"
remove_tmp

# 노트북에 복사된 파일 자체를 컨테이너에 다시 넣어 확인한다. 빈 DB도 quick_check는 ok라서 계정이 있는지도 본다.
# 빈 백업이 성공으로 쌓이면 좋은 백업이 밀려난다. 실패하면 옛 백업 지우기와 성공 기록까지 가지 않는다
if ! why=$(docker compose exec -T backend python -c "
import shutil, sqlite3, sys
path = '/app/data/backup-tmp.db'
with open(path, 'wb') as f:
    shutil.copyfileobj(sys.stdin.buffer, f)
why = ''
try:
    db = sqlite3.connect(path)
    if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
        why = 'DB 파일이 깨졌어요'
    elif not db.execute('SELECT count(*) FROM users').fetchone()[0]:
        why = '계정이 하나도 없어요'
    db.close()
except sqlite3.Error as e:
    why = 'DB를 못 읽었어요: %s' % e
if why:
    print(why)
    sys.exit(1)
" < "$part"); then
  echo "백업하지 않았어요(${why:-파일을 확인하지 못했어요}): backups/$name" >&2
  exit 1
fi
mv -- "$part" "backups/$name"

size=$(wc -c < "backups/$name")
docker compose exec -T backend python -c "
import datetime, json, os, sys
at = datetime.datetime.now().astimezone().isoformat(timespec='seconds')
with open('/app/data/last_backup.json.tmp', 'w') as f:
    json.dump({'at': at, 'size': int(sys.argv[1])}, f)
os.replace('/app/data/last_backup.json.tmp', '/app/data/last_backup.json')
" $size

ls -1t backups/app-*.db | tail -n +15 | while read f; do rm -f -- "$f"; done
echo "백업했어요: backups/$name"
