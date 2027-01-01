@echo off
cd /d %~dp0
if not exist .venv (
    py -m venv .venv
)
.venv\Scripts\python -m pip install -r requirements.txt pyinstaller
.venv\Scripts\pyinstaller --onefile --windowed --name FGO-Bond-Bonus --icon icon.ico --add-data "data;data" --add-data "sample_party.png;." --add-data "icon.png;." main.py
copy /y dist\FGO-Bond-Bonus.exe .
pause