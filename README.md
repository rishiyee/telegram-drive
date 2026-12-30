# Telegram Drive (prototype)

Shows a private Telegram channel as a drive in Windows Explorer.

## Download

**[Download TelegramDriveSetup.exe](https://github.com/rishiyee/telegram-drive/releases/latest/download/TelegramDriveSetup.exe)**
for 64-bit Windows 10 or 11.

The installer is not code-signed yet, so Windows may warn about an unknown publisher. To
check that your download was built from this repository, use the
[GitHub CLI](https://cli.github.com):
`gh attestation verify TelegramDriveSetup.exe --repo rishiyee/telegram-drive`

This is an early version. Do not keep the only copy of anything on it.

## Set up

1. Run the installer and open Telegram Drive. It does not need administrator rights.
2. If the app asks for the WinFsp driver, press **Install WinFsp** after signing in. This
   step needs administrator approval.
3. Create an app at https://my.telegram.org/apps and enter its API ID and API hash,
   then your phone number and the code Telegram sends you.
4. Choose a drive letter and press **Connect**.

Closing the window keeps the drive running in the system tray. To stop it, right-click the
tray icon and choose **Quit**. Tick **Start with Windows and connect in the background** to
have the drive ready after you sign in to Windows; it is off by default.

To try the drive without a Telegram account, run `TelegramDrive.exe --demo`. It keeps
files in a temporary folder on this PC instead.

## Reinstalling or moving to another PC

Sign in with the same Telegram account. The app finds your existing storage channel and
your files come back, even with a new API ID and hash. If the account has more than one
storage channel, the app uses the one with the most messages. Files that had not finished
uploading exist only on the old PC.

## Good to know

- New and changed files are saved on this PC first and uploaded about two seconds after
  they are closed. If the app closes before then, they upload the next time you connect.
- Deleting a file on the drive deletes it from Telegram permanently. There is no Recycle Bin copy.
- The largest file is about 2 GB (2,097,152,000 bytes).
- Changing part of a file uploads the whole file again.
- The app turns off auto-delete in the storage channel each time it connects. If you turn it on
  yourself, messages sent while it was on can still disappear.
- Files are not encrypted by this app; Telegram can read them.
- Files you post to the channel from your phone appear on the drive after you reconnect.
- Use one PC at a time. Two PCs do not see each other's changes until they reconnect.
- Telegram is not meant to be a file store. Heavy use may get an account limited,
  so do not keep the only copy of anything here.
- `%USERPROFILE%\.telegram-drive` holds your sign-in. Anyone with that folder can use
  your Telegram account, so never share it. To revoke it, open Telegram and go to
  Settings > Devices.

## Develop

    python -m venv .venv
    .venv\Scripts\pip install -r requirements.txt
    .venv\Scripts\python -m pytest tests
    .venv\Scripts\python -m tgdrive app --demo
    powershell -ExecutionPolicy Bypass -File build.ps1

Pushing a tag such as `v0.1.0` tests, builds and publishes a release. The tag must match
`__version__` in `tgdrive/__init__.py`.

- `store.py`: file tree, staging and background uploads
- `backend.py`: Telegram, and the local stand-in used by tests and the demo
- `drive.py`: WinFsp callbacks
- `service.py`: sign-in and mounting
- `app.py`: the window
- `background.py`: tray icon, start with Windows, single copy
