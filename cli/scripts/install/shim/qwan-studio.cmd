@echo off
rem QWAN_STUDIO_SHIM (managed by qwan installer)
rem Global `qwan-studio` launcher for cmd.exe. Delegates to the bundled runtime or Python.
setlocal EnableExtensions
set "SHIM_DIR=%~dp0"
set "PAYLOAD="
if exist "%SHIM_DIR%..\share\qwan\current\cli\src\studio\entry\__init__.py" set "PAYLOAD=%SHIM_DIR%..\share\qwan\current\cli\src"
if not defined PAYLOAD if defined QWAN_CLI_SRC if exist "%QWAN_CLI_SRC%\studio\entry\__init__.py" set "PAYLOAD=%QWAN_CLI_SRC%"
if not defined PAYLOAD if defined QWAN_HOME if exist "%QWAN_HOME%\cli\src\studio\entry\__init__.py" set "PAYLOAD=%QWAN_HOME%\cli\src"
if not defined PAYLOAD if exist "%SHIM_DIR%..\..\..\src\studio\entry\__init__.py" set "PAYLOAD=%SHIM_DIR%..\..\..\src"
if not defined PAYLOAD (
  echo qwan-studio: error [E_PAYLOAD_NOT_FOUND]: cannot locate QWAN Studio payload 1>&2
  echo   hint: reinstall with the QWAN installer, or set QWAN_CLI_SRC to the cli/src directory 1>&2
  exit /b 4
)

if defined QWAN_STUDIO_PYTHON goto :run_env
if defined QWAN_PYTHON goto :run_env2
if exist "%SHIM_DIR%..\share\qwan\current\venv\Scripts\python.exe" goto :run_venv
where py >nul 2>nul && goto :run_py
where python3 >nul 2>nul && goto :run_python3
where python >nul 2>nul && goto :run_python
where pwsh >nul 2>nul && goto :run_ps
echo qwan-studio: error [E_NO_PYTHON]: no Python interpreter found 1>&2
echo   hint: install Python 3.10 or newer, or set QWAN_STUDIO_PYTHON 1>&2
exit /b 7

:run_env
set "PY=%QWAN_STUDIO_PYTHON%"
goto :invoke
:run_env2
set "PY=%QWAN_PYTHON%"
goto :invoke
:run_venv
set "PY=%SHIM_DIR%..\share\qwan\current\venv\Scripts\python.exe"
goto :invoke
:run_py
set "PY=py -3"
goto :invoke
:run_python3
set "PY=python3"
goto :invoke
:run_python
set "PY=python"
goto :invoke
:run_ps
pwsh -NoProfile -ExecutionPolicy Bypass -File "%SHIM_DIR%qwan-studio.ps1" %*
exit /b %errorlevel%

:invoke
set "PYTHONPATH=%PAYLOAD%;%PAYLOAD%\..\vendor;%PYTHONPATH%"
%PY% -m studio.entry %*
exit /b %errorlevel%
