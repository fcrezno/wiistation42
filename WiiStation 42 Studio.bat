@echo off
rem WiiStation 42 Studio: the planner and the channel maker in one window.
rem Needs Python 3 (python.org) with Pillow: py -m pip install pillow
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw -3 "app\studio.pyw" & exit /b)
where pythonw >nul 2>nul && (start "" pythonw "app\studio.pyw" & exit /b)
echo Python 3 was not found. Install it from https://www.python.org/downloads/ and run this again.
pause
