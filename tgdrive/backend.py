"""Where the bytes live: a Telegram channel, or a local folder that imitates one."""
import asyncio
import itertools
import json
import logging
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path

CHUNK = 512 * 1024
log = logging.getLogger("tgdrive")


@dataclass
class Record:
    """One channel message."""
    msg_id: int
    text: str
    has_file: bool = False
    size: int = 0
    filename: str = ""
    mtime: int = 0


class LocalBackend:
    """Behaves like the channel but stores messages in a folder (tests, --demo)."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        used = [int(p.stem) for p in self.root.glob("*.json")]
        self._ids = itertools.count(max(used, default=0) + 1)

    def _meta(self, msg_id):
        return self.root / f"{msg_id}.json"

    def _data(self, msg_id):
        return self.root / f"{msg_id}.bin"

    def _save(self, msg_id, text, filename):
        self._meta(msg_id).write_text(
            json.dumps({"text": text, "filename": filename}), encoding="utf-8")

    def list(self):
        for meta in sorted(self.root.glob("*.json"), key=lambda p: int(p.stem)):
            msg_id, d = int(meta.stem), json.loads(meta.read_text(encoding="utf-8"))
            data = self._data(msg_id)
            has = data.exists()
            yield Record(msg_id, d["text"], has, data.stat().st_size if has else 0,
                         d["filename"], int(meta.stat().st_mtime))

    def upload(self, path, name, text):
        msg_id = next(self._ids)
        shutil.copyfile(path, self._data(msg_id))
        self._save(msg_id, text, name)
        return msg_id

    def post(self, text):
        msg_id = next(self._ids)
        self._save(msg_id, text, "")
        return msg_id

    def edit(self, msg_id, text):
        old = json.loads(self._meta(msg_id).read_text(encoding="utf-8"))
        self._save(msg_id, text, old["filename"])

    def delete(self, msg_ids):
        for m in msg_ids:
            self._meta(m).unlink(missing_ok=True)
            self._data(m).unlink(missing_ok=True)

    def read(self, msg_id, offset, length):
        with open(self._data(msg_id), "rb") as f:
            f.seek(offset)
            return f.read(length)

    def close(self):
        pass


async def keep_forever(client, channel):
    """Turn off Telegram's auto-delete timer, which would erase stored files."""
    from telethon.tl.functions.channels import GetFullChannelRequest
    from telethon.tl.functions.messages import SetHistoryTTLRequest
    full = await client(GetFullChannelRequest(channel))
    if full.full_chat.ttl_period:
        await client(SetHistoryTTLRequest(channel, 0))
        log.warning("Turned off auto-delete in the storage channel")


class TelegramBackend:
    """Runs Telethon on its own thread and exposes blocking calls."""

    def __init__(self, session, api_id, api_hash, channel_id):
        from telethon import TelegramClient
        from telethon.tl.types import PeerChannel
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        self._media = {}

        async def start():
            client = TelegramClient(str(session), api_id, api_hash)
            await client.connect()
            if not await client.is_user_authorized():
                await client.disconnect()
                raise PermissionError("Telegram signed this PC out. Sign in again.")
            channel = await client.get_input_entity(PeerChannel(channel_id))
            await keep_forever(client, channel)
            return client, channel

        try:
            self._client, self._chan = self._run(start())
        except BaseException:
            self._loop.call_soon_threadsafe(self._loop.stop)
            raise

    def _run(self, coro, timeout=60):
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout)
        except TimeoutError:
            future.cancel()
            raise

    def list(self):
        async def fetch():
            out = []
            async for m in self._client.iter_messages(self._chan, reverse=True):
                if m.action:  # "channel created" and similar service messages
                    continue
                f = m.file if (m.document or m.photo) else None
                name = (f.name or f"telegram_{m.id}{f.ext or ''}") if f else ""
                out.append(Record(m.id, m.raw_text or "", bool(f), f.size if f else 0,
                                  name, int(m.date.timestamp())))
            return out
        return self._run(fetch(), None)

    def upload(self, path, name, text):
        from telethon.tl.types import DocumentAttributeFilename
        msg = self._run(self._client.send_file(
            self._chan, str(path), caption=text, force_document=True, parse_mode=None,
            attributes=[DocumentAttributeFilename(name)]), None)
        return msg.id

    def post(self, text):
        return self._run(self._client.send_message(
            self._chan, text, parse_mode=None, link_preview=False)).id

    def edit(self, msg_id, text):
        from telethon.errors import MessageNotModifiedError
        try:
            self._run(self._client.edit_message(
                self._chan, msg_id, text, parse_mode=None, link_preview=False))
        except MessageNotModifiedError:
            pass

    def delete(self, msg_ids):
        self._run(self._client.delete_messages(self._chan, list(msg_ids)))

    def read(self, msg_id, offset, length):
        from telethon.errors import FileReferenceExpiredError

        async def fetch():
            for attempt in (1, 2):
                media = self._media.get(msg_id)
                if media is None:
                    msg = await self._client.get_messages(self._chan, ids=msg_id)
                    if msg is None or msg.media is None:
                        raise FileNotFoundError(f"message {msg_id} is gone")
                    media = self._media[msg_id] = msg.media
                try:
                    out = bytearray()
                    async for part in self._client.iter_download(
                            media, offset=offset, request_size=CHUNK,
                            limit=-(-length // CHUNK)):
                        out += part
                    return bytes(out[:length])
                except FileReferenceExpiredError:
                    self._media.pop(msg_id, None)
                    if attempt == 2:
                        raise
        return self._run(fetch(), 120)

    def close(self):
        async def stop():
            await self._client.disconnect()
        self._run(stop())
        self._loop.call_soon_threadsafe(self._loop.stop)
