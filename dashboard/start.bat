@echo off
cd /d "%~dp0"
title ThermoControl Dashboard
where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] python not found. Install Python 3 and check "Add python.exe to PATH".
  pause
  exit /b 1
)
python -c "import paho.mqtt.client" >nul 2>nul
if errorlevel 1 (
  echo [INFO] Installing missing dependency paho-mqtt ...
  python -m pip install paho-mqtt
)
python server.py
pause
