@echo off
rem Daily tennis news collection. Windows Task Scheduler runs this file at 17:50 every day (30 minute limit).
rem Korean description: see CLAUDE.md. Output is appended to collect.log in this folder.
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
echo ==== %date% %time% start >> collect.log
"..\.venv\Scripts\python.exe" -m src.collect >> collect.log 2>&1
echo ==== end (exit code %errorlevel%) >> collect.log
