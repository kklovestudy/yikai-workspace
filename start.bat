@echo off
rem Invest Workbench - Windows launcher (MVP).
rem 1) Release package (has wheels\): install offline from the bundled uv.exe, python\ and wheels\ on first run.
rem    Git clone: uv sync in the foreground (first run downloads Python 3.12 + locked deps).
rem 2) python -m workbench start: single-instance check, start backend with pythonw (no console),
rem    poll /api/health, then open an Edge --app window. On failure it prints startup.log and we pause here.
rem "start.bat --install-only" (used by the Windows installer): set up the environment and stop.
rem This file stays ASCII-only on purpose: cmd.exe misparses UTF-8 Chinese text in some Windows builds.
setlocal
cd /d "%~dp0"
if "%~1"=="--install-only" set "WORKBENCH_NO_PAUSE=1"

if not exist "pyproject.toml" (
  echo.
  echo [ERROR] Program files are missing. Extract the whole zip to a folder first,
  echo then run start.bat from that folder. Do not run it from inside the zip.
  echo.
  if not "%WORKBENCH_NO_PAUSE%"=="1" pause
  exit /b 1
)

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

if exist "wheels\requirements.txt" goto offline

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
goto run

:offline
rem installed.txt is written last, so an interrupted install is redone on the next start.
rem The python check catches a moved or copied folder: a venv stores the absolute path of its python.
set "STAMP=.venv\installed.txt"
if not exist "%STAMP%" goto install
fc /b "wheels\requirements.txt" "%STAMP%" >nul 2>nul || goto install
".venv\Scripts\python.exe" -c "" >nul 2>nul || goto install
goto run

:install
echo Installing from this package ^(no download, only needed once, about a minute^) ...
if exist "%STAMP%" del "%STAMP%"
"%UV%" venv --quiet --no-config --offline --clear --python "python\python.exe" .venv || goto install_failed
"%UV%" pip sync --no-config --offline --no-cache --no-index --find-links wheels --require-hashes --link-mode copy --compile-bytecode --python ".venv\Scripts\python.exe" "wheels\requirements.txt" || goto install_failed
rem Relative to site-packages, so it needs no build step.
>".venv\Lib\site-packages\workbench.pth" echo ..\..\..\src
rem Verify, and let antivirus scan the libraries now instead of during the startup check.
".venv\Scripts\python.exe" -c "import workbench.server" || goto install_failed
copy /b /y "wheels\requirements.txt" "%STAMP%" >nul || goto install_failed
set "FIRST_RUN=1"
goto run

:install_failed
echo.
echo [ERROR] Offline install failed. See the messages above.
echo If the workbench or Claude is still using this folder, exit it first, then run start.bat again.
echo Otherwise extract the zip again to a new folder and retry.
if not "%WORKBENCH_NO_PAUSE%"=="1" pause
exit /b 1

:run
if "%~1"=="--install-only" exit /b 0
".venv\Scripts\python.exe" -m workbench start %*
if errorlevel 1 (
  if not "%WORKBENCH_NO_PAUSE%"=="1" pause
  exit /b 1
)
rem Keep the address on screen after the first install, in case no window shows up.
if defined FIRST_RUN if not "%WORKBENCH_NO_PAUSE%"=="1" (
  echo.
  echo Setup finished. You can close this window, the workbench keeps running.
  pause
)
endlocal
