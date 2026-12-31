@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ========================================
echo  RefreshSwitcher - Telepites
echo ========================================
echo.

REM A hibat mindenhol az %ERRORLEVEL% pontos erteke donti el: az
REM "if errorlevel 1" a negativ kodot (igy er veget egy osszeomlott
REM program) sikernek venne.

set "VENV=.venv"
set "VPY=%VENV%\Scripts\python.exe"
set "FORCE="
set "ELEVATED="

:parse_args
if "%~1"=="" goto args_done
if /i "%~1"=="frissit" goto arg_frissit
if /i "%~1"=="admin" goto arg_admin
echo HIBA: ismeretlen parameter: %1
echo.
echo Hasznalat:  telepites.bat [frissit] [admin]
echo   frissit   a csomagok frissitese a legujabb verziora
echo   admin     emelt jogu feladat (rendszergazdai parancssorbol inditsd)
echo.
pause
exit /b 1
:arg_frissit
set "FORCE=1"
shift
goto parse_args
:arg_admin
set "ELEVATED=--elevated"
shift
goto parse_args
:args_done

REM --- 1. Python megkeresese --------------------------------------------
REM A "py" launcher az elsodleges: a puszta "python" a Microsoft Store
REM helyorzoje lehet, ami megnyitja a Store-t es nem csinal semmit.
set "PY=py -3"
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if "%ERRORLEVEL%"=="0" goto python_ok

set "PY=python"
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if "%ERRORLEVEL%"=="0" goto python_ok

echo HIBA: nem talalhato Python 3.11 vagy ujabb.
echo.
echo Toltsd le innen: https://www.python.org/downloads/
echo Telepiteskor jelold be az "Add Python to PATH" opciot.
echo.
pause
exit /b 1
:python_ok
echo [1/4] Python megvan.

REM --- 2. Virtualis kornyezet -------------------------------------------
REM Sajat .venv mappa: a csomagok nem keverednek mas programokeval, es a
REM rendszer Pythonja erintetlen marad.
if not exist "%VPY%" goto venv_create

REM A meglevo venv is lehet hasznalhatatlan: a rendszer Pythonjat azota
REM eltavolitottad vagy frissitetted, vagy a letrehozasa felbeszakadt (akkor
REM a pip hianyzik belole). Ilyenkor ujraepitjuk.
"%VPY%" -c "import sys, pip; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if "%ERRORLEVEL%"=="0" goto venv_ok
echo [2/4] A meglevo virtualis kornyezet hasznalhatatlan, ujraepites...
REM A futo program fajljait a Windows nem engedi torolni, ezert elobb leall.
%PY% -m refreshswitcher stop
if not "%ERRORLEVEL%"=="0" goto stop_failed
goto venv_build

:venv_create
echo [2/4] Virtualis kornyezet letrehozasa a(z) %VENV% mappaban...
:venv_build
%PY% -m venv --clear "%VENV%"
if not "%ERRORLEVEL%"=="0" goto venv_failed
"%VPY%" -c "import pip" >nul 2>&1
if "%ERRORLEVEL%"=="0" goto venv_ok

:venv_failed
echo.
echo HIBA: nem sikerult letrehozni a virtualis kornyezetet a(z)
echo   "%CD%\%VENV%"
echo mappaban. Ha a projekt OneDrive ala esik, vagy a mappa csak olvashato,
echo helyezd at egy sima helyi mappaba (pl. C:\RefreshSwitcher).
echo.
pause
exit /b 1

:stop_failed
echo.
echo HIBA: a futo programot nem sikerult leallitani, ezert a csomagjai most
echo nem cserelhetok. Lepj ki a tray ikon menujebol (Kilepes), majd futtasd
echo ujra ezt a fajlt.
echo.
pause
exit /b 1

:venv_ok
echo [2/4] Virtualis kornyezet keszen all.

REM --- 3. Fuggosegek ----------------------------------------------------
if defined FORCE goto install_deps
"%VPY%" -c "import psutil, pystray, PIL, win32api" >nul 2>&1
if "%ERRORLEVEL%"=="0" goto deps_ok
:install_deps
echo [3/4] Fuggosegek telepitese (elso alkalommal eltarthat egy percig)...
REM A futo program betoltott csomagjait a pip nem tudna kicserelni.
%PY% -m refreshswitcher stop
if not "%ERRORLEVEL%"=="0" goto stop_failed
"%VPY%" -m pip install --upgrade --quiet pip
"%VPY%" -m pip install --upgrade -r requirements.txt
if not "%ERRORLEVEL%"=="0" goto deps_failed

:deps_ok
REM A pywin32 kulon ellenorzest erdemel: a DLL-jei nem mindig toltodnek be
REM elsore, es enelkul a program nem tudja allitani a kijelzot.
"%VPY%" -c "import win32api" >nul 2>&1
if not "%ERRORLEVEL%"=="0" goto pywin32_failed
echo [3/4] Fuggosegek rendben.
goto do_install

:deps_failed
echo.
echo HIBA: nem sikerult telepiteni a fuggosegeket.
echo Ellenorizd az internetkapcsolatot, majd futtasd ujra ezt a fajlt.
echo.
pause
exit /b 1

:pywin32_failed
echo.
echo HIBA: a pywin32 nem toltodott be. Probald meg ezt a parancsot:
echo   "%VPY%" -m pywin32_postinstall -install
echo.
pause
exit /b 1

REM --- 4. Automatikus inditas -------------------------------------------
:do_install
echo [4/4] Task Scheduler feladat letrehozasa es inditas...
echo.
REM A venv Pythonjaval futtatjuk, ezert az utemezett feladat is a venv
REM pythonw.exe-jere fog mutatni -- nem a rendszer Pythonjara.
"%VPY%" -m refreshswitcher install %ELEVATED%
if not "%ERRORLEVEL%"=="0" goto task_failed

echo.
echo ========================================
echo  KESZ
echo ========================================
echo.
echo A RefreshSwitcher fut, es minden bejelentkezeskor elindul.
echo Az ora melletti tray ikonon lathato a jelenlegi Hz.
echo.
echo Beallitasok:  config.json  (a program menet kozben ujraolvassa)
echo Eltavolitas:  eltavolitas.bat
echo.
pause
exit /b 0

:task_failed
echo.
echo Az utolso lepes nem sikerult, az oka a fenti uzenetben olvashato.
echo Ha hianyzo jogosultsagra panaszkodik ("Access is denied"), inditsd ezt a
echo fajlt jobb klikk -^> "Futtatas rendszergazdakent" modon.
echo.
pause
exit /b 1
