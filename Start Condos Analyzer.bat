@echo off
title Condos.ca Rental Analyzer
cd /d "%~dp0"

echo ============================================
echo   Condos.ca Rental Analyzer
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found on this PC.
    echo Install it from https://www.python.org/downloads/ then run this again.
    echo.
    pause
    exit /b 1
)

rem curl_cffi is what gets us past condos.ca's Cloudflare check - plain requests
rem is blocked on the TLS handshake, before any header is even read.
python -c "import flask, requests, curl_cffi" >nul 2>nul
if errorlevel 1 (
    echo Installing required packages, one moment...
    python -m pip install --quiet flask requests curl_cffi
)

echo Starting... your browser will open automatically.
echo Keep this window open while you use the app. Close it to stop.
echo.

python app.py

echo.
echo Server stopped.
pause
