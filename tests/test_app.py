"""Window and background behaviour, with the WinFsp mount replaced by a stand-in."""
import gc
import threading
import time
import winreg

import pytest

from tgdrive import app as app_module
from tgdrive import background, service


class FakeStore:
    def pending(self):
        return 0


class FakeSession:
    error = None

    def __init__(self, demo):
        if FakeSession.error:
            raise FakeSession.error
        self.store, self.stop = FakeStore(), threading.Event()

    def serve(self, letter):
        self.letter = letter
        self.stop.wait()

    def unmount(self, thread):
        self.stop.set()
        thread.join(5)
        return True

    def close(self):
        pass


@pytest.fixture
def make(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "HOME", tmp_path)
    monkeypatch.setattr(service, "Session", FakeSession)
    monkeypatch.setattr(service, "load_fuse", lambda: None)
    monkeypatch.setattr(service, "free_letters", lambda: ["C"])  # must exist to look mounted
    monkeypatch.setattr(app_module, "RETRY_MS", 200)
    FakeSession.error = None
    yield lambda **k: app_module.App(demo=True, **k)
    gc.collect()  # free the window on this thread, as main() does


def pump(app, until):
    end = time.monotonic() + 8
    while not until():
        assert time.monotonic() < end, "timed out"
        app.update()
        time.sleep(0.01)


def quit_and_check(app):
    gone = []
    real = app.tray.stop
    app.tray.stop = lambda: (gone.append(1), real())
    app.quit_app()
    end = time.monotonic() + 8
    while not gone and time.monotonic() < end:
        app.tk.dooneevent(2)  # DONT_WAIT
        time.sleep(0.01)
    assert gone


def test_close_keeps_drive_connected(make):
    app = make()
    app.connect()
    pump(app, lambda: app.session)
    session = app.session
    app.on_close()
    assert app.state() == "withdrawn" and app.session is session
    app.show()
    assert app.state() == "normal"
    quit_and_check(app)
    assert session.stop.is_set()


def test_background_start_retries_until_online(make):
    FakeSession.error = ConnectionError("no network")
    app = make(hidden=True)
    pump(app, lambda: "no network" in app.status["text"])
    assert app.state() == "withdrawn"
    FakeSession.error = None
    pump(app, lambda: app.session)
    assert app.state() == "withdrawn"
    quit_and_check(app)


def test_background_start_shows_window_when_user_is_needed(make):
    FakeSession.error = PermissionError("signed out")
    app = make(hidden=True)
    pump(app, lambda: app.state() == "normal")
    quit_and_check(app)


def test_start_with_windows(monkeypatch):
    key = r"Software\TelegramDriveTest"
    monkeypatch.setattr(background, "RUN_KEY", key)
    try:
        assert background.starts_with_windows() is None
        background.set_start_with_windows(False)
        background.set_start_with_windows(True)
        assert background.starts_with_windows().endswith('" --background')
        background.set_start_with_windows(False)
        assert background.starts_with_windows() is None
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
