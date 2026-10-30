@echo off
call conda activate py310
cd /d "%~dp0.."
python main.py
pause
