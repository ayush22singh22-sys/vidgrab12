@echo off
rem Runs VidGrab from source. Needs Python 3.10+; everything else is installed on first start.
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw app.py & exit /b)
where pythonw >nul 2>nul && (start "" pythonw app.py & exit /b)
echo Python was not found. Install it from https://www.python.org/downloads/
pause
