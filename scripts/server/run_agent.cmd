@echo off
rem 루다 연결기를 켜 두고, 꺼지면 30초 뒤 다시 켠다(서버 노트북, PowerShell 없이). 작업 스케줄러가 로그인 때 실행한다.
rem 등록: scripts\server\install_tasks.cmd   기록: %LOCALAPPDATA%\import-auto\agent.log
chcp 65001 >nul
cd /d "%~dp0..\.."
set AGENT_SERVER=http://127.0.0.1:8100
set PYTHONUTF8=1
if not exist "%LOCALAPPDATA%\import-auto" mkdir "%LOCALAPPDATA%\import-auto"
:loop
echo %date% %time% 연결기 시작>> "%LOCALAPPDATA%\import-auto\agent.log"
python scripts\agent.py serve >> "%LOCALAPPDATA%\import-auto\agent.log" 2>&1
echo %date% %time% 연결기 꺼짐, 30초 뒤 다시 켬>> "%LOCALAPPDATA%\import-auto\agent.log"
timeout /t 30 /nobreak >nul
goto loop
