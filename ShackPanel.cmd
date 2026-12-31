@echo off
title ShackPanel - close this window to stop
cd /d "%~dp0"
.venv\Scripts\python -m shackpanel --open
if errorlevel 1 pause
