@echo off
rem 에이셉 비밀번호와 핀둬둬 QR 그림이 Aside 폴더와 연결기 기록에 남았는지 찾아본다. 더블클릭한다(관리자 권한으로 열지 않는다).
rem 읽기만 한다. 비밀번호를 적는 곳은 없다. 로그인 정보를 등록한(연결기가 도는) Windows 사용자로 열어야 한다.
chcp 65001 >nul
cd /d "%~dp0..\.."
set PYTHONUTF8=1
python -B scripts\leftover_check.py %*
pause
