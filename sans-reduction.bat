@echo off
setlocal
pushd "%~dp0" || exit /b 1

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m sans_reduction.gui %*
) else (
    python -m sans_reduction.gui %*
)
set "GUI_EXIT_CODE=%ERRORLEVEL%"

if not "%GUI_EXIT_CODE%"=="0" (
    echo.
    echo GUI exited with code %GUI_EXIT_CODE%.
    echo For first-time setup, run these commands from the project directory:
    echo   python -m venv .venv
    echo   .venv\Scripts\python.exe -m pip install ".[gui]"
    pause
)

popd
exit /b %GUI_EXIT_CODE%
