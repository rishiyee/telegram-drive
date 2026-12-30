# Builds dist\TelegramDrive\TelegramDrive.exe
Set-Location $PSScriptRoot
$python = if (Test-Path .\.venv\Scripts\python.exe) { ".\.venv\Scripts\python.exe" } else { "python" }
& $python -m PyInstaller --noconfirm --windowed --name TelegramDrive --hidden-import mfusepy --hidden-import pystray._win32 --copy-metadata telethon --copy-metadata mfusepy --copy-metadata pystray --copy-metadata pillow --copy-metadata pyaes --copy-metadata rsa --copy-metadata pyasn1 run_app.py
exit $LASTEXITCODE
