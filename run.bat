@echo off
python "%~dp0app.py"
if errorlevel 1 (
    echo.
    echo Something went wrong. Make sure dependencies are installed:
    echo   pip install -r requirements.txt
    pause
)
