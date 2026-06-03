@echo off
setlocal
title TeamDL Bot + Server

cd /d "%~dp0"

echo ==========================================
echo   TeamDL Bot + Server Launcher
echo ==========================================
echo.

if not exist ".env" (
    echo [ERROR] File .env tidak ditemukan di folder ini:
    echo %cd%
    echo.
    echo Pastikan file .env ada dan BOT_TOKEN sudah diisi.
    echo.
    pause
    exit /b 1
)

set "PYTHON_EXE="

if exist ".venv\Scripts\python.exe" (
    set "PYTHON_EXE=.venv\Scripts\python.exe"
) else (
    where python >nul 2>nul
    if not errorlevel 1 (
        set "PYTHON_EXE=python"
    )
)

if "%PYTHON_EXE%"=="" (
    where py >nul 2>nul
    if not errorlevel 1 (
        set "PYTHON_EXE=py"
    )
)

if "%PYTHON_EXE%"=="" (
    echo [ERROR] Python tidak ditemukan.
    echo Install Python dulu, lalu jalankan file ini lagi.
    echo.
    pause
    exit /b 1
)

echo Folder proyek : %cd%
echo Python        : %PYTHON_EXE%
echo.
echo Menjalankan bot dan server...
echo Tekan CTRL+C untuk menghentikan.
echo.

%PYTHON_EXE% -m bot.main

echo.
echo Bot/server berhenti. Jika ada error, cek pesan di atas atau logs\error.log.
echo.
pause
