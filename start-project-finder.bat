@echo off
rem Double-click launcher for Project Finder (Windows).
rem Runs project_finder.py with whatever Python 3 it finds first.
cd /d "%~dp0"
py -3 project_finder.py
if errorlevel 1 python project_finder.py
pause
