@echo off
setlocal
cd /d "%~dp0"
set "EVO_MODE=always"
echo ALWAYS - Kamera dauerhaft wach, Hersteller-App blockiert. Strg+C zum Stoppen.
py -3 src\evo_server.py
pause
