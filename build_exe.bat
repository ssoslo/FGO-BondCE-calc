@echo off
cd /d %~dp0
if not exist .venv\Scripts\python.exe (
    py -m venv .venv
)
.venv\Scripts\python -m pip install -r requirements.txt pyinstaller -c constraints.txt
.venv\Scripts\python -m PyInstaller --noconfirm FGO-Bond-Bonus.spec
copy /y dist\FGO-Bond-Bonus.exe .
pause