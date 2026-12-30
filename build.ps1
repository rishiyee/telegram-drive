# Builds dist\TelegramDrive\TelegramDrive.exe
Set-Location $PSScriptRoot
& .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --windowed --name TelegramDrive --hidden-import mfusepy --hidden-import pystray._win32 run_app.py
exit $LASTEXITCODE
