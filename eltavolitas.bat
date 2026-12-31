@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ========================================
echo  RefreshSwitcher - Eltavolitas
echo ========================================
echo.

REM A venv nelkul is mukodik: az eltavolitashoz nem kell egyetlen kulso
REM csomag sem. A venv azert az elso, mert abban biztosan van Python; ha
REM viszont kozben hasznalhatatlanna valt, a rendszer Pythonja jon.
set PY=".venv\Scripts\python.exe"
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if "%ERRORLEVEL%"=="0" goto run
set "PY=py -3"
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if "%ERRORLEVEL%"=="0" goto run
set "PY=python"
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if "%ERRORLEVEL%"=="0" goto run

echo HIBA: nem talalhato hasznalhato Python, ezert kezzel kell eltavolitani:
echo   1. Lepj ki a programbol a tray ikon menujebol.
echo   2. Futtasd ezt a parancsot:
echo        schtasks /delete /tn DisplayRefreshRateSwitcher /f
echo.
pause
exit /b 1

:run
%PY% -m refreshswitcher remove
if not "%ERRORLEVEL%"=="0" goto failed
echo.
echo A .venv mappa es a config.json megmaradt.
echo Ha ezeket is torolni akarod, egyszeruen torold a projekt mappat.
echo.
pause
exit /b 0

:failed
echo.
echo Az eltavolitas nem sikerult maradektalanul, az oka a fenti uzenetben
echo olvashato. Ha hianyzo jogosultsagra panaszkodik ("Access is denied"),
echo inditsd ezt a fajlt jobb klikk -^> "Futtatas rendszergazdakent" modon.
echo.
pause
exit /b 1
