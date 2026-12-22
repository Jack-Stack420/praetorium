@echo off
cd /d "%~dp0"
title LLM Memory Monitor
python llm_monitor.py %*
if errorlevel 1 pause
