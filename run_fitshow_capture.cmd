@echo off
setlocal
where py >nul 2>nul
if errorlevel 1 (
    echo Python was not found. Install Python 3.11 or newer from python.org, then run this file again.
    pause
    exit /b 1
)
py -m pip install --user bleak
if errorlevel 1 (
    echo Could not install the BLE dependency.
    pause
    exit /b 1
)
py "%~dp0fitshow_capture.py" %*
pause
