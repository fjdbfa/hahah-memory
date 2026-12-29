@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not defined HAHAH_HOME set "HAHAH_HOME=%LOCALAPPDATA%\HahahMemory"
set "PY=%HAHAH_HOME%\venv\Scripts\python.exe"
set "PYTHONUTF8=1"
if /i "%~1"=="setup" goto setup
if /i "%~1"=="setup-lite" goto setup
if not exist "%PY%" (
    echo Run windows.cmd setup first.
    exit /b 1
)
"%PY%" -B -X utf8 windows_local.py %*
exit /b %errorlevel%

:setup
if not exist "%PY%" (
    py -3.11 -m venv "%HAHAH_HOME%\venv" || exit /b 1
)
set "DEPS=-r requirements.txt"
if /i "%~1"=="setup-lite" set "DEPS=sqlite-vec==0.1.9"
where uv >nul 2>&1
if errorlevel 1 goto pip
uv pip install --python "%PY%" %DEPS% || exit /b 1
if /i "%~1"=="setup-lite" goto init
uv pip install --python "%PY%" --no-deps rapidocr-onnxruntime==1.4.4 || exit /b 1
goto init
:pip
"%PY%" -m pip install %DEPS% || exit /b 1
if /i "%~1"=="setup-lite" goto init
"%PY%" -m pip install --no-deps rapidocr-onnxruntime==1.4.4 || exit /b 1
:init
"%PY%" -B -X utf8 windows_local.py setup
exit /b %errorlevel%
