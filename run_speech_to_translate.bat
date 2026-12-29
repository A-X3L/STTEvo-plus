@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "VENV_DIR=%~dp0.venv"
set "NEED_INSTALL=0"

if exist "%VENV_DIR%\Scripts\python.exe" (
    set "PYTHON_EXE=%VENV_DIR%\Scripts\python.exe"
    set "PYTHONW_EXE=%VENV_DIR%\Scripts\pythonw.exe"
    "!PYTHON_EXE!" -c "import pycaw, comtypes" >nul 2>&1
    if errorlevel 1 (
        set "NEED_INSTALL=1"
    )
) else (
    echo [Speech to Translate] Creation de l'environnement virtuel portable...
    python -m venv "%VENV_DIR%"
    if errorlevel 1 (
        echo [ERREUR] Python 3.10+ est requis dans le PATH.
        pause
        exit /b 1
    )
    set "PYTHON_EXE=%VENV_DIR%\Scripts\python.exe"
    set "PYTHONW_EXE=%VENV_DIR%\Scripts\pythonw.exe"
    set "NEED_INSTALL=1"
)

if "!NEED_INSTALL!"=="1" (
    echo [Speech to Translate] Installation des dependances dans le venv...
    "!PYTHON_EXE!" -m pip install --upgrade pip
    "!PYTHON_EXE!" -m pip install -r "%~dp0requirements.txt"
    if errorlevel 1 (
        echo [ERREUR] Echec de l'installation des dependances.
        pause
        exit /b 1
    )
)

if /i "%~1"=="--console" (
    "!PYTHON_EXE!" "%~dp0main.py" %*
) else (
    start "" "!PYTHONW_EXE!" "%~dp0main.py" %*
)
endlocal