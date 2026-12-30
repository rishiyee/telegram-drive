# Builds dist\TelegramDrive\TelegramDrive.exe
Set-Location $PSScriptRoot
$python = if (Test-Path .\.venv\Scripts\python.exe) { ".\.venv\Scripts\python.exe" } else { "python" }
& $python -m PyInstaller --noconfirm --windowed --name TelegramDrive --exclude-module PIL.ImageMath --exclude-module PIL._imagingmath --hidden-import mfusepy --hidden-import pystray._win32 --copy-metadata telethon --copy-metadata mfusepy --copy-metadata pystray --copy-metadata pillow --copy-metadata pyaes --copy-metadata rsa --copy-metadata pyasn1 run_app.py
if ($LASTEXITCODE) { exit $LASTEXITCODE }
# GHSA-rr9w-vmjp-9cg9 has no fixed Pillow release yet, so its code must not ship.
if (Get-ChildItem dist -Recurse -Filter "*imagingmath*") { throw "ImageMath was bundled" }
