@echo off
rem 에이셉 로그인 정보를 이 노트북에 등록하는 창을 연다. 더블클릭한다(관리자 권한으로 열지 않는다).
rem 연결기가 도는 Windows 사용자로 열어야 연결기가 읽을 수 있다. 저장하는 곳: Windows 자격 증명 관리자
chcp 65001 >nul
cd /d "%~dp0..\.."
set PYTHONUTF8=1
python scripts\login_setup.py
if errorlevel 1 pause
