"""Tray icon, start with Windows, and allowing only one copy of the app."""
import ctypes
import sys
import threading
import winreg
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "TelegramDrive"


def command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --background'
    script = Path(__file__).resolve().parent.parent / "run_app.py"
    return f'"{Path(sys.executable).with_name("pythonw.exe")}" "{script}" --background'


def starts_with_windows():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, VALUE)[0]
    except FileNotFoundError:
        return None


def set_start_with_windows(on):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if on:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, command())
        elif starts_with_windows():
            winreg.DeleteValue(key, VALUE)


class SingleInstance:
    """The first copy owns a named event; later copies signal it and leave."""

    def __init__(self, name):
        self._k = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k.CreateEventW.restype = ctypes.c_void_p
        self._event = ctypes.c_void_p(
            self._k.CreateEventW(None, False, False, f"Local\\{name}"))
        self.first = ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS

    def signal(self):
        self._k.SetEvent(self._event)

    def on_signal(self, callback):
        def wait():
            while self._k.WaitForSingleObject(self._event, 0xFFFFFFFF) == 0:
                callback()
        threading.Thread(target=wait, daemon=True).start()


def make_tray(title, on_show, on_explore, on_quit, connected):
    import pystray
    from PIL import Image, ImageDraw
    image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 14, 60, 50), 8, fill="#229ED9")
    draw.rectangle((12, 36, 36, 40), fill="white")
    draw.ellipse((45, 33, 53, 41), fill="white")
    icon = pystray.Icon("TelegramDrive", image, title, pystray.Menu(
        pystray.MenuItem("Open Telegram Drive", lambda: on_show(), default=True),
        pystray.MenuItem("Open in Explorer", lambda: on_explore(),
                         enabled=lambda _: connected()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", lambda: on_quit())))
    icon.thread = threading.Thread(target=icon.run, daemon=True)
    icon.thread.start()
    return icon
