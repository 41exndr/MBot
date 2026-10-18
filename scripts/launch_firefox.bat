@echo off
setlocal enabledelayedexpansion

set "MARIONETTE_PORT=2828"
set "PROFILE_DIR=%USERPROFILE%\firefox-marionette-profile"

if not defined FIREFOX_EXE (
    if exist "C:\Program Files\Mozilla Firefox\firefox.exe" (
        set "FIREFOX_EXE=C:\Program Files\Mozilla Firefox\firefox.exe"
    ) else if exist "C:\Program Files (x86)\Mozilla Firefox\firefox.exe" (
        set "FIREFOX_EXE=C:\Program Files (x86)\Mozilla Firefox\firefox.exe"
    )
)

if not defined FIREFOX_EXE (
    echo Error: No se encontro Firefox en las rutas estandar.
    echo Edite FIREFOX_EXE al inicio de este script.
    pause
    exit /b 1
)

if not exist "%PROFILE_DIR%" (
    echo Creando perfil de automatizacion en: %PROFILE_DIR%
    mkdir "%PROFILE_DIR%" 2>nul
)

netstat -ano | findstr /R /C:":%MARIONETTE_PORT% .*LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo El puerto %MARIONETTE_PORT% ya esta en uso.
    echo Firefox con Marionette parece estar ejecutandose.
    pause
    exit /b 0
)

echo Iniciando Firefox en modo automatizacion...
start "" "%FIREFOX_EXE%" -no-remote -marionette -start-debugger-server %MARIONETTE_PORT% -profile "%PROFILE_DIR%"
echo Interfaz grafica iniciada. Ejecute python src/main.py en otra terminal.
pause
endlocal