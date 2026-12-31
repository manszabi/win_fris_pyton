@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ========================================
echo  RefreshSwitcher - Build
echo ========================================
echo.

REM Ha van virtualis kornyezet (telepites.bat), abban dolgozunk -- igy a
REM build ugyanazokat a csomagverziokat hasznalja, mint a futo program.
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
echo Hasznalt Python: %PY%
echo.

"%PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if "%ERRORLEVEL%"=="0" goto python_ok
echo HIBA: Python 3.11 vagy ujabb szukseges.
echo Futtasd eloszor a telepites.bat fajlt.
echo.
pause
exit /b 1
:python_ok

echo Fuggosegek ellenorzese...
"%PY%" -m pip install --quiet --upgrade pip
REM A requirements-dev.txt a CI-ben is kiprobalt PyInstaller-verziot rogziti, es
REM a tesztekhez szukseges pytestet is tartalmazza.
"%PY%" -m pip install --quiet -r requirements-dev.txt
if "%ERRORLEVEL%"=="0" goto deps_ok
echo HIBA: Nem sikerult telepiteni a fuggosegeket!
echo.
pause
exit /b 1
:deps_ok

echo Tesztek futtatasa...
"%PY%" -m pytest -q
if "%ERRORLEVEL%"=="0" goto build
echo.
echo FIGYELEM: a tesztek nem futottak le hibatlanul.
choice /c IN /m "Folytatod a buildet? [I]gen / [N]em"
if not "%ERRORLEVEL%"=="1" exit /b 1

:build
echo.
echo PyInstaller build indul...
"%PY%" -m PyInstaller --noconfirm --clean RefreshSwitcher.spec
if "%ERRORLEVEL%"=="0" goto build_ok
echo.
echo HIBA: A build nem sikerult!
echo Ha a dist\RefreshSwitcher.exe eppen fut, elobb lepj ki belole.
echo.
pause
exit /b 1
:build_ok

REM A meglevo config.json-t NEM irjuk felul - az a felhasznalo beallitasa.
if exist "dist\config.json" goto config_kept
copy /Y config.json "dist\config.json" >nul
echo Alapertelmezett config.json kimasolva a dist mappaba.
goto done
:config_kept
echo A dist\config.json mar letezik, valtozatlanul hagyva.
:done

echo.
echo ========================================
echo  Build KESZ!
echo ========================================
echo.
echo   dist\RefreshSwitcher.exe
echo   dist\config.json
echo.
echo Masold mindkettot egy irhato mappaba (NE a Program Files ala),
echo es futtasd a RefreshSwitcher.exe-t.
echo.
echo Automatikus inditas bejelentkezeskor:  RefreshSwitcher.exe install
echo Kikapcsolasa:                          RefreshSwitcher.exe remove
echo.
pause
exit /b 0
