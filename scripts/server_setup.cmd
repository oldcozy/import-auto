@echo off
rem 써봄 서버 노트북에서 루다를 올리거나 다시 올린다(PowerShell 없이 cmd와 Docker만). 여러 번 실행해도 된다.
rem   scripts\server_setup.cmd [https://buy.oldcozy.com]
rem 써봄 컨테이너와 포트(3000/8000)는 건드리지 않는다. 루다는 프런트 3100, 백엔드 8100.
chcp 65001 >nul
setlocal
cd /d "%~dp0.."
set PUBLIC_URL=%~1

echo.
echo == 상태 점검
systeminfo | findstr /C:"Total Physical Memory" /C:"Available Physical Memory" /C:"총 실제 메모리" /C:"사용 가능한 실제 메모리"
where docker >nul 2>nul || (echo Docker가 없어요. Docker Desktop을 켜 주세요. & exit /b 1)
docker info >nul 2>nul || (echo Docker Desktop이 꺼져 있어요. 켠 뒤 다시 실행해 주세요. & exit /b 1)
docker --version
where aside >nul 2>nul && (echo aside: 있음) || (echo aside: 없음^(나중에 설치^))
netstat -ano | findstr /R /C:":3100 .*LISTENING" /C:":8100 .*LISTENING"

echo.
echo == 코드 받기
git pull --ff-only || exit /b 1
git log --oneline -1

echo.
echo == Docker 빌드 (처음엔 몇 분 걸려요)
if not exist .env copy .env.example .env >nul
docker compose build || (echo 빌드 실패: 위 글을 보여 주세요. & exit /b 1)

echo.
echo == .env 비밀값 채우기(화면에 안 보임)
docker compose run --rm --no-deps -v "%cd%":/repo backend python /repo/scripts/make_env.py /repo/.env %PUBLIC_URL% || exit /b 1

echo.
echo == 켜기
docker compose up -d || exit /b 1

echo.
echo == 확인
set OK=
for /L %%i in (1,1,30) do (
  if not defined OK (
    curl -s -m 3 http://localhost:8100/api/health | findstr /C:"true" >nul && set OK=1
    if not defined OK timeout /t 2 /nobreak >nul
  )
)
if defined OK (echo 백엔드 8100: 응답함) else (echo 백엔드 8100: 응답 없음 - docker compose logs backend 를 보여 주세요)
curl -s -o nul -w "프런트 3100: %%{http_code}\n" -m 20 http://localhost:3100/login
docker stats --no-stream --format "{{.Name}}  {{.MemUsage}}" | findstr import-auto
docker compose exec -T backend python -c "from app.db import SessionLocal; from app import users; print('계정 수:', users.count_users(SessionLocal()))"

echo.
echo 끝. 이 창의 글을 보여 주세요.
endlocal
