"""Sign-in and mounting, shared by the app window and the command line."""
import json
import msvcrt
import os
import tempfile
import time
import uuid
from pathlib import Path

from .backend import LocalBackend, TelegramBackend
from .store import Store

HOME = Path.home() / ".telegram-drive"
CHANNEL = "Telegram Drive Storage"


class SetupError(Exception):
    """A problem the user can fix; the text is shown as is."""


def config():
    path = HOME / "config.json"
    return json.loads(path.read_text()) if path.exists() else {}


def settings():
    path = HOME / "settings.json"
    return json.loads(path.read_text()) if path.exists() else {}


def save_settings(**changes):
    HOME.mkdir(exist_ok=True)
    (HOME / "settings.json").write_text(json.dumps(settings() | changes))


def is_set_up():
    return "channel_id" in config()


class Login:
    """One sign-in attempt. Every method is a coroutine on the same event loop."""

    def __init__(self, api_id, api_hash):
        from telethon import TelegramClient
        HOME.mkdir(exist_ok=True)
        self.api_id, self.api_hash = api_id, api_hash
        self.client = TelegramClient(str(HOME / "account"), api_id, api_hash)

    async def send_code(self, phone):
        """True if this PC is already signed in and no code is needed."""
        self.phone = phone
        await self.client.connect()
        if await self.client.is_user_authorized():
            return True
        await self.client.send_code_request(phone)
        return False

    async def enter_code(self, code):
        """False if the account also has a two-step verification password."""
        from telethon.errors import SessionPasswordNeededError
        try:
            await self.client.sign_in(self.phone, code)
            return True
        except SessionPasswordNeededError:
            return False

    async def enter_password(self, password):
        await self.client.sign_in(password=password)

    async def finish(self):
        """Create the storage channel once and remember it."""
        from telethon.tl.functions.channels import CreateChannelRequest
        cfg = config()
        if "channel_id" not in cfg:
            made = await self.client(CreateChannelRequest(
                CHANNEL, "Files for Telegram Drive. Do not edit the messages here.",
                broadcast=True))
            cfg["channel_id"] = made.chats[0].id
        cfg.update(api_id=self.api_id, api_hash=self.api_hash)
        (HOME / "config.json").write_text(json.dumps(cfg))
        await self.client.disconnect()


def load_fuse():
    try:
        import mfusepy
        return mfusepy
    except (OSError, ImportError) as e:
        raise SetupError("WinFsp, the free driver that adds the drive letter, "
                         "is not installed.") from e


class Session:
    """The storage, opened, and optionally mounted as a drive."""

    def __init__(self, demo=False):
        if demo:
            base = Path(tempfile.gettempdir()) / "telegram-drive-demo"
        elif is_set_up():
            base = HOME
        else:
            raise SetupError("Sign in to Telegram first.")
        base.mkdir(exist_ok=True)
        self._lock = open(base / "lock", "w")
        try:
            msvcrt.locking(self._lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self._lock.close()
            raise SetupError("Telegram Drive is already running.")
        self.backend = self.store = self.ops = None
        try:
            if demo:
                self.backend = LocalBackend(base / "channel")
            else:
                cfg = config()
                self.backend = TelegramBackend(base / "account", cfg["api_id"],
                                               cfg["api_hash"], cfg["channel_id"])
            self.store = Store(self.backend, base / "staging")
        except BaseException:
            self.close()
            raise

    def serve(self, letter):
        """Mount and block until unmounted."""
        from .drive import DriveOps
        fuse = load_fuse()
        self.letter = letter
        self.ops = DriveOps(self.store, fuse.fuse_exit)
        fuse.FUSE(self.ops, f"{letter}:", foreground=True, uid=-1, gid=-1,
                  volname="Telegram", FileSystemName="Telegram")

    def unmount(self, thread, timeout=15):
        """WinFsp can only be told to stop from inside a callback, so cause one."""
        self.ops.stopping = True
        end = time.monotonic() + timeout
        while thread.is_alive() and time.monotonic() < end:
            os.path.exists(f"{self.letter}:\\{uuid.uuid4().hex}")
            thread.join(0.3)
        return not thread.is_alive()

    def close(self):
        if self.store:
            self.store.close()
        if self.backend:
            self.backend.close()
        self._lock.close()


def free_letters():
    return [c for c in "TUVWXYZGHIJKLMNOPQRSF" if not os.path.exists(f"{c}:\\")]
