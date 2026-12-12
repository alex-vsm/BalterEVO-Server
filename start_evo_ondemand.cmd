@echo off
setlocal
cd /d "%~dp0"
set "EVO_MODE=ondemand"
echo ON-DEMAND - App bleibt frei, solange niemand zuschaut. Strg+C zum Stoppen.
py -3 src\evo_server.py
pause
