@echo off
setlocal
cd /d "%~dp0"
echo.
echo   Balter EVO Server
echo     [1] On-Demand   App bleibt frei, wenn niemand zuschaut
echo     [2] Always      Kamera dauerhaft wach, blockiert die Hersteller-App
echo.
choice /c 12 /n /m "   Modus [1/2]: "
if errorlevel 2 (set "EVO_MODE=always") else (set "EVO_MODE=ondemand")
echo.
echo   Modus %EVO_MODE%  -  Strg+C zum Stoppen
echo.
set "PYTHONPATH=%~dp0src"
py -3 -m evo
pause
