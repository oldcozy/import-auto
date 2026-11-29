@echo off
rem 서버 노트북에서 한 번 실행한다(관리자 권한 필요 없음). 작업 스케줄러에 두 가지를 등록한다.
rem   1) import-auto 연결기: Windows 로그인 때 자동 실행(최소화 창)
rem   2) import-auto DB 백업: 매일 04:00, WSL 안에서 SQLite를 D:\prod\app\import-auto\backups 로 복사(14일치)
rem 해제: schtasks /delete /tn "import-auto 연결기" /f  와  schtasks /delete /tn "import-auto DB 백업" /f
chcp 65001 >nul
cd /d "%~dp0..\.."
set ROOT=%cd%
schtasks /create /f /tn "import-auto 연결기" /sc onlogon /rl limited /tr "cmd /c start \"루다 연결기\" /min \"%ROOT%\scripts\server\run_agent.cmd\""
schtasks /create /f /tn "import-auto DB 백업" /sc daily /st 04:00 /rl limited /tr "wsl -d Ubuntu --cd /mnt/d/prod/app/import-auto -- sh scripts/server/backup.sh"
echo.
echo 등록했어요. 지금 연결기를 켜려면: schtasks /run /tn "import-auto 연결기"
echo 기록: %LOCALAPPDATA%\import-auto\agent.log
