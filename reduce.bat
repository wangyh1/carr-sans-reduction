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
set "MASK_PATH="
if /I "%~4"=="--overwrite" (
    set "OVERWRITE_ARG=--overwrite"
) else (
    set "MASK_PATH=%~4"
)
if /I "%~5"=="--overwrite" set "OVERWRITE_ARG=--overwrite"

if defined MASK_PATH (
    "%PYTHON%" -m sans_reduction.cli reduce "%~1" ^
        --config "%~2" ^
        --wavelength "%~3" ^
        --mask "%MASK_PATH%" ^
        --output-dir "%OUTPUT%" ^
        %OVERWRITE_ARG%
) else (
    "%PYTHON%" -m sans_reduction.cli reduce "%~1" ^
        --config "%~2" ^
        --wavelength "%~3" ^
        --output-dir "%OUTPUT%" ^
        %OVERWRITE_ARG%
)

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
    echo   %~nx0 "path\to\sample.txt" "path\to\config.yaml" WAVELENGTH_ANGSTROM
    echo   %~nx0 "path\to\sample.txt" "path\to\config.yaml" WAVELENGTH_ANGSTROM --overwrite
    echo   %~nx0 "path\to\sample.txt" "path\to\config.yaml" WAVELENGTH_ANGSTROM "path\to\mask.yaml" [--overwrite]
    exit /b 2
