#!/bin/sh
# 써봄 서버 노트북의 WSL(우분투)에서 루다를 처음 올리거나 다시 올린다. 여러 번 실행해도 된다.
#   (Windows cmd) wsl -d Ubuntu --cd /mnt/d/prod/ruda -- sh scripts/server/setup.sh [https://ruda.oldcozy.com]
# 코드 받기(git pull)는 Windows 쪽에서 먼저 한다(저장소는 Windows git으로 받았다).
# 써봄 컨테이너는 건드리지 않는다. 비밀값은 화면에 찍지 않는다.
set -e
cd "$(dirname "$0")/../.."
URL="${1:-}"

echo; echo "== 상태 점검"
free -m | sed -n '1,2p'
docker --version
echo "돌고 있는 컨테이너:"; docker ps --format '  {{.Names}}  {{.Status}}'
git log --oneline -1 2>/dev/null || true

echo; echo "== .env"
[ -f .env ] || cp .env.example .env
# 노트북 WSL(virtioproxy)은 127.0.0.1로 연 포트가 Windows로 넘어오지 않아 연결기가 서버에 못 닿는다
# (2026-12-01: .env.example에서 온 빈 'PUBLISH_HOST='가 남아 127.0.0.1로 열려 있었음)
if grep -q '^PUBLISH_HOST=[^[:space:]]' .env; then :
elif grep -q '^PUBLISH_HOST=' .env; then sed -i 's/^PUBLISH_HOST=[[:space:]]*$/PUBLISH_HOST=0.0.0.0/' .env
else printf '\nPUBLISH_HOST=0.0.0.0\n' >> .env; fi
echo "PUBLISH_HOST: $(grep '^PUBLISH_HOST=' .env | cut -d= -f2)"

echo; echo "== Docker 빌드 (처음엔 몇 분 걸려요)"
docker compose build

echo; echo "== .env 비밀값 채우기(화면에 안 보임)"
docker compose run --rm --no-deps -v "$PWD":/repo backend python /repo/scripts/make_env.py /repo/.env $URL

echo; echo "== 켜기"
docker compose up -d

echo; echo "== 확인"
ok=""
for i in $(seq 1 30); do
  if curl -s -m 3 http://127.0.0.1:8100/api/health | grep -q true; then ok=1; break; fi
  sleep 2
done
[ -n "$ok" ] && echo "백엔드 8100: 응답함" || echo "백엔드 8100: 응답 없음 - docker compose logs backend 를 보여 주세요"
echo "프런트 3100: $(curl -s -o /dev/null -w '%{http_code}' -m 20 http://127.0.0.1:3100/login)"
docker stats --no-stream --format '{{.Name}}  {{.MemUsage}}' | grep import-auto || true
docker compose exec -T backend python -c "from app.db import SessionLocal; from app import users; print('계정 수:', users.count_users(SessionLocal()))"
echo; echo "끝. 이 창의 글을 보여 주세요."
