@echo off
title Rebuild Condos Analyzer exe
cd /d "%~dp0"

echo ============================================
echo   Rebuilding CondosAnalyzer.exe
echo ============================================
echo.

taskkill /IM CondosAnalyzer.exe /F >nul 2>nul

where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found. Install it, then run this again.
    echo.
    pause
    exit /b 1
)

python -c "import PyInstaller" >nul 2>nul
if errorlevel 1 (
    echo Installing PyInstaller, one moment...
    python -m pip install --quiet pyinstaller
)

echo Building... this takes about a minute.
echo.
python -m PyInstaller --noconfirm CondosAnalyzer.spec
if errorlevel 1 (
    echo.
    echo BUILD FAILED - see the messages above.
    echo.
    pause
    exit /b 1
)

copy /Y "dist\CondosAnalyzer.exe" "CondosAnalyzer.exe" >nul

echo.
echo ============================================
echo   Done. CondosAnalyzer.exe is up to date.
echo ============================================
echo.
pause
