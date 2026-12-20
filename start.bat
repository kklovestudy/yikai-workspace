@echo off
rem Invest Workbench - Windows launcher (MVP).
rem 1) uv sync in the foreground (first run downloads Python 3.12 + locked deps; progress and errors stay visible)
rem 2) python -m workbench start: single-instance check, start backend with pythonw (no console),
rem    poll /api/health, then open an Edge --app window. On failure it prints startup.log and we pause here.
rem This file stays ASCII-only on purpose: cmd.exe misparses UTF-8 Chinese text in some Windows builds.
setlocal
cd /d "%~dp0"

set "UV="
if exist "%~dp0uv.exe" set "UV=%~dp0uv.exe"
if not defined UV (
  where uv >nul 2>nul && set "UV=uv"
)
if not defined UV (
  echo.
  echo [ERROR] uv was not found.
  echo Put uv.exe next to start.bat, or install uv: https://docs.astral.sh/uv/
  echo.
  if not "%WORKBENCH_NO_PAUSE%"=="1" pause
  exit /b 1
)

echo Preparing environment ^(uv sync^) ...
"%UV%" sync --frozen --no-dev --inexact
if errorlevel 1 (
  echo.
  echo [ERROR] uv sync failed. See the messages above.
echo If the workbench is still running ^(e.g. after git pull updated dependencies^),
echo click the exit button at the top right of the workbench window first, then run start.bat again.
  echo If PyPI or the Python download is slow or blocked, set UV_DEFAULT_INDEX / UV_PYTHON_INSTALL_MIRROR
  echo to a mirror, or use the offline package. See README.
  if not "%WORKBENCH_NO_PAUSE%"=="1" pause
  exit /b 1
)

".venv\Scripts\python.exe" -m workbench start %*
if errorlevel 1 (
  if not "%WORKBENCH_NO_PAUSE%"=="1" pause
  exit /b 1
)
endlocal
