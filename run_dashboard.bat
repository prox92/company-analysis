@echo off
chcp 65001 > nul
title Open DART 기업분석 대시보드
cd /d "%~dp0"

echo ========================================================
echo   Open DART 기반 기업분석 대시보드를 시작합니다...
echo ========================================================

if exist ".venv\Scripts\activate.bat" (
    call ".venv\Scripts\activate.bat"
) else (
    echo [오류] 가상환경^(.venv^)을 찾을 수 없습니다.
    pause
    exit /b 1
)

streamlit run app.py
if errorlevel 1 (
    echo.
    echo [오류] Streamlit 실행 중 문제가 발생했습니다.
    pause
)
