@echo off
setlocal
cd /d "%~dp0"
if exist evo.env for /f "usebackq tokens=1,* delims==" %%a in (`powershell -NoProfile -Command "(Get-Content evo.env) -notmatch '^#'"`) do set "%%a=%%b"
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
py -3 src\evo_server.py
pause
