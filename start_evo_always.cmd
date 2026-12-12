@echo off
setlocal
cd /d "%~dp0"
set "EVO_MODE=always"
echo ALWAYS - Kamera dauerhaft wach, Hersteller-App blockiert. Strg+C zum Stoppen.
set "PYTHONPATH=%~dp0src"
py -3 -m evo
pause
