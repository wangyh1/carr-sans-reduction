@echo off
setlocal

rem 无论从哪个目录调用，都切换到项目根目录
cd /d "%~dp0"

set "PYTHON=%~dp0.venv\Scripts\python.exe"
set "OUTPUT=%~dp0output"

if not exist "%PYTHON%" (
    echo Error: virtual environment not found:
    echo %PYTHON%
    echo Please create .venv and install the project first.
    exit /b 1
)

if "%~1"=="" goto :usage
if "%~2"=="" goto :usage
if "%~3"=="" goto :usage

set "OVERWRITE_ARG="
if /I "%~4"=="--overwrite" set "OVERWRITE_ARG=--overwrite"

"%PYTHON%" -m sans_reduction.cli reduce ^
    --instrument-config "%~1" ^
    --batch-config "%~2" ^
    --sample-info "%~3" ^
    --output-dir "%OUTPUT%" ^
    %OVERWRITE_ARG%

set "EXIT_CODE=%ERRORLEVEL%"

if "%EXIT_CODE%"=="0" (
    echo.
    echo Reduction completed successfully.
    echo Output directory: %OUTPUT%
) else (
    echo.
    echo Reduction failed with exit code %EXIT_CODE%.
)

exit /b %EXIT_CODE%

:usage
    echo Usage:
    echo   %~nx0 "path\to\instrument.yaml" "path\to\batch.yaml" "path\to\sample_info.yaml"
    echo   %~nx0 "path\to\instrument.yaml" "path\to\batch.yaml" "path\to\sample_info.yaml" --overwrite
    exit /b 2
