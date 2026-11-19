@echo off
rem HXAR: heat exchanger AR analysis window (pywebview). Falls back to the browser if pywebview is missing.
cd /d "%~dp0"
start "" pythonw -X utf8 "%~dp0HXAR.pyw"
