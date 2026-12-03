@echo off
rem 루다 연결기를 켜 두고, 꺼지면 30초 뒤 다시 켠다(서버 노트북, PowerShell 없이). 작업 스케줄러가 로그인 때 실행한다.
rem 등록: scripts\server\install_tasks.cmd   기록: %LOCALAPPDATA%\import-auto\agent.log
chcp 65001 >nul
cd /d "%~dp0..\.."
rem 서버: Tailscale 먼저, 안 되면 127.0.0.1(WSL 중계 끊김, 2026-12-03)
set AGENT_SERVER=http://100.118.184.104:8100,http://127.0.0.1:8100
set PYTHONUTF8=1
rem 연결기 번호 파일(배포가 이걸로 끄고 켜졌는지 봄, 러너는 /mnt/c로 읽음)                                           
set AGENT_PID_FILE=%ProgramData%\infra-deploy\ruda-agent.pid
if not exist "%ProgramData%\infra-deploy" mkdir "%ProgramData%\infra-deploy"
if not exist "%LOCALAPPDATA%\import-auto" mkdir "%LOCALAPPDATA%\import-auto"
:loop
echo %date% %time% 연결기 시작>> "%LOCALAPPDATA%\import-auto\agent.log"
python scripts\agent.py serve >> "%LOCALAPPDATA%\import-auto\agent.log" 2>&1
rem 새 연결기가 켜져 이 연결기가 물러났으면(끝 코드 3) 이 반복도 끝낸다(둘이 번갈아 켜지지 않게)
if %errorlevel%==3 (
  echo %date% %time% 새 연결기에 넘기고 끝냄>> "%LOCALAPPDATA%\import-auto\agent.log"
  exit /b 0
)
echo %date% %time% 연결기 꺼짐, 30초 뒤 다시 켬>> "%LOCALAPPDATA%\import-auto\agent.log"
timeout /t 30 /nobreak >nul
goto loop
