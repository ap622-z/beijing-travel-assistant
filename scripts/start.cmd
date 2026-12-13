@echo off
setlocal EnableExtensions
chcp 65001 >nul
pushd "%~dp0.." || exit /b 1
set "PYTHONUTF8=1"
set "PY=.venv311\Scripts\python.exe"
set "UV_LINK_MODE=copy"

if /i not "%~1"=="--setup-only" if exist "%PY%" (
    "%PY%" scripts\is_running.py
    if not errorlevel 1 goto success
)

where.exe uv >nul 2>nul
if errorlevel 1 (
    echo 请先安装 uv，并重新打开终端。
    goto failure
)
for %%F in ("data\processed\attractions.json" "data\curated\attraction_intros.json") do (
    if not exist "%%~F" (
        echo 缺少 %%~F，请检查项目文件是否完整。
        goto failure
    )
)

if not exist "%PY%" goto create
"%PY%" -c "import sys; sys.exit(sys.version_info[:2] != (3, 11))" >nul 2>nul
if not errorlevel 1 goto install

:create
echo 正在用 uv 准备 Python 3.11 环境…
uv venv --no-project --managed-python --allow-existing --python 3.11 .venv311
if errorlevel 1 goto failure

:install
uv pip install --python "%PY%" -r requirements.txt -c requirements-win311.lock --quiet
if errorlevel 1 goto failure
if /i "%~1"=="--setup-only" goto success

if not exist ".runtime\tmp" mkdir ".runtime\tmp"
set "TEMP=%CD%\.runtime\tmp"
set "TMP=%TEMP%"
echo 漫游北京  http://127.0.0.1:8501
echo 保持窗口打开。按 Ctrl+C 可以停止本地服务。
"%PY%" -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501 --browser.gatherUsageStats false
if errorlevel 1 goto failure

:success
popd
exit /b 0

:failure
echo 未能启动，请查看上面的信息。如果服务已在运行，请直接打开 http://127.0.0.1:8501
if "%~1"=="" pause
popd
exit /b 1
