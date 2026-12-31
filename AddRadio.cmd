@echo off
title ShackPanel - add a radio
cd /d "%~dp0"
.venv\Scripts\python -m shackpanel --add-radio
pause
