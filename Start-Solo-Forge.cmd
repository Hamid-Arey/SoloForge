@echo off
cd /d "%~dp0"
python -m lottery_miner --open
if errorlevel 1 pause
