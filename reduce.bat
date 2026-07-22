@echo off
setlocal

rem 无论从哪个目录调用，都切换到项目根目录
cd /d "%~dp0"

set "PYTHON=%~dp0.venv\Scripts\python.exe"
set "CONFIG=%~dp0config\reduction.yaml"
set "OUTPUT=%~dp0output"

if not exist "%PYTHON%" (
    echo Error: virtual environment not found:
    echo %PYTHON%
    echo Please create .venv and install the project first.
    exit /b 1
)

if "%~1"=="" goto :usage
if "%~2"=="" goto :usage

set "OVERWRITE_ARG="
if /I "%~3"=="--overwrite" set "OVERWRITE_ARG=--overwrite"

"%PYTHON%" -m sans_reduction.cli reduce "%~1" ^
    --config "%CONFIG%" ^
    --wavelength "%~2" ^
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
    echo   %~nx0 "path\to\sample.txt" WAVELENGTH_ANGSTROM
    echo   %~nx0 "path\to\sample.txt" WAVELENGTH_ANGSTROM --overwrite
    exit /b 2
