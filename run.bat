@echo off
cd /d %~dp0
if not exist .venv\Scripts\python.exe (
  echo Creating virtual environment for the first run...
  py -m venv .venv
)
rem Install again if an earlier install was interrupted
.venv\Scripts\python -c "import PySide6.QtWidgets, PIL, mss, numpy" 2>nul || .venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
pause