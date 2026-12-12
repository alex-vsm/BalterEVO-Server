@echo off
setlocal
cd /d "%~dp0"
set "EVO_MODE=ondemand"
echo ON-DEMAND - App bleibt frei, solange niemand zuschaut. Strg+C zum Stoppen.
set "PYTHONPATH=%~dp0src"
py -3 -m evo
pause
