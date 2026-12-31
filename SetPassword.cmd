@echo off
title ShackPanel password
cd /d "%~dp0"
.venv\Scripts\python -m shackpanel --set-password
pause
