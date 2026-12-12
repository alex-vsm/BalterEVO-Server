@echo off
setlocal
cd /d "%~dp0"
if exist evo.env for /f "usebackq tokens=1,* delims==" %%a in (`powershell -NoProfile -Command "(Get-Content evo.env) -notmatch '^#'"`) do set "%%a=%%b"
set "EVO_MODE=always"
echo ALWAYS - Kamera dauerhaft wach, Hersteller-App blockiert. Strg+C zum Stoppen.
py -3 src\evo_server.py
pause
