"""File tree on top of a backend.

Each file or folder is one message whose text is a small JSON record holding its id,
its parent's id and its name, so renaming or moving a folder edits a single message.
The channel is the only index. Changed files wait in a local staging folder, survive a
restart there, and are uploaded in the background.
"""
import errno
import itertools
import json
import logging
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("tgdrive")
BLOCK = 1024 * 1024
CACHE_BLOCKS = 64
MAX_FILE = 4000 * 512 * 1024  # Telegram's limit for a non-Premium account
ROOT = ""


def fail(code):
    raise OSError(code, os.strerror(code))


@dataclass(eq=False)
class Node:
    id: str
    parent: str
    name: str
    is_dir: bool = False
    size: int = 0
    mtime: int = 0
    msg_id: int | None = None
    old_msgs: list = field(default_factory=list)  # delete once the upload is safe
    local: bool = False       # newest content is in staging
    dirty: bool = False       # needs uploading
    gen: int = 0              # goes up on every content change
    writers: set = field(default_factory=set)
    due: float = 0
    fails: int = 0
    fh: object = None
    deleted: bool = False
    fetch: threading.Lock = field(default_factory=threading.Lock)

    def record(self):
        return json.dumps({"tgd": 1, "id": self.id, "parent": self.parent,
                           "name": self.name, "dir": self.is_dir, "mtime": self.mtime},
                          ensure_ascii=False, separators=(",", ":"))


class Store:
    def __init__(self, backend, staging, delay=2.0):
        self.backend, self.delay = backend, delay
        self.staging = Path(staging)
        self.staging.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.wake = threading.Condition(self.lock)
        self.nodes = {ROOT: Node(ROOT, ROOT, "", True, mtime=int(time.time()))}
        self.kids = {ROOT: {}}
        self.handles = {}
        self._fhs = itertools.count(1)
        self._blocks = OrderedDict()
        self._stop = False
        self._load()
        self._worker = threading.Thread(target=self._upload_loop, daemon=True)
        self._worker.start()

    # ---- loading ---------------------------------------------------------
    def _load(self):
        found = {}
        for r in self.backend.list():
            try:
                d = json.loads(r.text)
                n = Node(d["id"], d["parent"], d["name"], d["dir"], r.size, d["mtime"], r.msg_id)
            except (ValueError, KeyError, TypeError):
                if not r.has_file:
                    continue  # ordinary chat text
                # A file somebody posted by hand, e.g. from a phone.
                name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", r.filename).rstrip(". ") or "file"
                n = Node(f"m{r.msg_id}", ROOT, name, False, r.size, r.mtime, r.msg_id)
            if n.id in found:
                log.warning("Message %s is an older copy of %r; ignoring it",
                            found[n.id].msg_id, n.name)
            found[n.id] = n  # messages arrive oldest first, so the newest wins

        pending = set()
        for meta in self.staging.glob("*.json"):
            d = json.loads(meta.read_text(encoding="utf-8"))
            data = self._path(d["id"])
            if not data.exists():
                continue
            pending.add(d["id"])
            for i in [i for i, n in found.items() if n.msg_id in d["old_msgs"]]:
                del found[i]
            found[d["id"]] = Node(d["id"], d["parent"], d["name"], False,
                                  data.stat().st_size, d["mtime"], d["msg_id"], d["old_msgs"],
                                  local=True, dirty=True)
        for data in self.staging.glob("*.data"):
            if data.stem not in pending:
                data.unlink()  # never finished being written

        for n in found.values():
            self.nodes[n.id] = n
            if n.is_dir:
                self.kids[n.id] = {}
        for n in sorted(found.values(), key=lambda n: n.msg_id or 0):
            if n.parent not in self.kids:
                n.parent = ROOT
            if n.name.casefold() in self.kids[n.parent]:
                stem, ext = os.path.splitext(n.name)
                n.name = f"{stem} ({n.id[:8]}){ext}"
            self.kids[n.parent][n.name.casefold()] = n

    # ---- lookup ----------------------------------------------------------
    def find(self, path):
        with self.lock:
            n = self.nodes[ROOT]
            for part in filter(None, path.split("/")):
                if not n.is_dir:
                    fail(errno.ENOTDIR)
                n = self.kids[n.id].get(part.casefold())
                if n is None:
                    fail(errno.ENOENT)
            return n

    def _parent_of(self, path):
        head, _, name = path.rstrip("/").rpartition("/")
        parent = self.find(head)
        if not parent.is_dir:
            fail(errno.ENOTDIR)
        if len(name) > 255:
            fail(errno.ENAMETOOLONG)
        return parent, name

    def listdir(self, path):
        with self.lock:
            n = self.find(path)
            if not n.is_dir:
                fail(errno.ENOTDIR)
            return [k.name for k in self.kids[n.id].values()]

    def used(self):
        with self.lock:
            return sum(n.size for n in self.nodes.values())

    def _net(self, what, *args):
        """Backend call whose failure Explorer should see as an I/O error."""
        try:
            return getattr(self.backend, what)(*args)
        except Exception as e:
            log.error("Telegram %s failed: %r", what, e)
            raise OSError(errno.EIO, f"Telegram {what} failed") from e

    # ---- metadata changes ------------------------------------------------
    def mkdir(self, path):
        with self.lock:
            parent, name = self._parent_of(path)
            if name.casefold() in self.kids[parent.id]:
                fail(errno.EEXIST)
            n = Node(uuid.uuid4().hex, parent.id, name, True, mtime=int(time.time()))
            n.msg_id = self._net("post", n.record())
            self.nodes[n.id] = n
            self.kids[n.id] = {}
            self.kids[parent.id][name.casefold()] = n

    def rmdir(self, path):
        with self.lock:
            n = self.find(path)
            if not n.is_dir:
                fail(errno.ENOTDIR)
            if self.kids[n.id]:
                fail(errno.ENOTEMPTY)
            self._net("delete", [n.msg_id])
            del self.kids[n.id]
            self._forget(n)

    def unlink(self, path):
        with self.lock:
            n = self.find(path)
            if n.is_dir:
                fail(errno.EISDIR)
            msgs = [m for m in (n.msg_id, *n.old_msgs) if m]
            if msgs:
                self._net("delete", msgs)
            self._forget(n)

    def _forget(self, n):
        n.deleted, n.dirty = True, False
        self.nodes.pop(n.id, None)
        siblings = self.kids.get(n.parent, {})
        if siblings.get(n.name.casefold()) is n:
            del siblings[n.name.casefold()]
        self._drop_local(n)

    def rename(self, old, new):
        with self.lock:
            n = self.find(old)
            parent, name = self._parent_of(new)
            up = parent
            while up.id != ROOT:
                if up is n:
                    fail(errno.EINVAL)  # folder into itself
                up = self.nodes[up.parent]
            target = self.kids[parent.id].get(name.casefold())
            if target is n:
                target = None
            if target and (target.is_dir or n.is_dir):
                fail(errno.EEXIST)
            before = n.parent, n.name
            n.parent, n.name = parent.id, name
            try:
                self._save_record(n)
            except OSError:
                n.parent, n.name = before
                raise
            del self.kids[before[0]][before[1].casefold()]
            if target:
                msgs = [m for m in (target.msg_id, *target.old_msgs) if m]
                if n.dirty or n.writers:
                    n.old_msgs += msgs  # keep the old version until ours is uploaded
                    self._save_record(n)
                elif msgs:
                    try:
                        self._net("delete", msgs)
                    except OSError:
                        pass  # already logged; it reappears under another name on remount
                self._forget(target)
            self.kids[parent.id][name.casefold()] = n

    def set_mtime(self, path, mtime):
        with self.lock:
            n = self.find(path)
            if n.id == ROOT or n.mtime == int(mtime):
                return
            before, n.mtime = n.mtime, int(mtime)
            try:
                self._save_record(n)
            except OSError:
                n.mtime = before
                raise

    def _save_record(self, n):
        if n.dirty:
            self._journal(n)
        elif not n.writers:
            self._net("edit", n.msg_id, n.record())

    # ---- staging ---------------------------------------------------------
    def _path(self, node_id):
        return self.staging / f"{node_id}.data"

    def _journal(self, n):
        """Record a finished local change, so a restart can still upload it."""
        meta = self.staging / f"{n.id}.json"
        tmp = meta.with_suffix(".tmp")
        tmp.write_text(json.dumps({"id": n.id, "parent": n.parent, "name": n.name,
                                   "mtime": n.mtime, "msg_id": n.msg_id,
                                   "old_msgs": n.old_msgs}), encoding="utf-8")
        os.replace(tmp, meta)

    def _drop_local(self, n):
        if n.fh:
            n.fh.close()
            n.fh = None
        n.local = False
        (self.staging / f"{n.id}.json").unlink(missing_ok=True)
        try:
            self._path(n.id).unlink(missing_ok=True)
        except PermissionError:
            pass  # the uploader has it open and removes it when it finishes

    def _make_local(self, n, keep):
        """Bring content into staging before the first change to it."""
        with n.fetch:
            with self.lock:
                if n.local:
                    return
                msg_id, size = n.msg_id, n.size
            f = open(self._path(n.id), "w+b")
            try:
                for off in range(0, size if keep else 0, BLOCK):
                    f.write(self._net("read", msg_id, off, min(BLOCK, size - off)))
                if keep and f.tell() != size:
                    fail(errno.EIO)
            except BaseException:
                f.close()
                raise
            with self.lock:
                n.fh, n.local = f, True
                if not keep:
                    n.size = 0

    def _change(self, n, fh, action, keep=True):
        while True:
            self._make_local(n, keep)
            with self.lock:
                if n.deleted:
                    fail(errno.ENOENT)
                if not n.local:
                    continue  # an upload just finished and released it
                if n.fh is None:
                    n.fh = open(self._path(n.id), "r+b")
                n.gen += 1
                n.mtime = int(time.time())
                result = action(n.fh)
                if fh in self.handles:
                    n.writers.add(fh)
                else:
                    self._mark_dirty(n)
                return result

    def _mark_dirty(self, n):
        n.fh.flush()
        n.dirty, n.fails = True, 0
        n.due = time.monotonic() + self.delay
        self._journal(n)
        self.wake.notify_all()

    # ---- file content ----------------------------------------------------
    def create(self, path):
        with self.lock:
            parent, name = self._parent_of(path)
            if name.casefold() in self.kids[parent.id]:
                fail(errno.EEXIST)
            n = Node(uuid.uuid4().hex, parent.id, name, mtime=int(time.time()))
            n.fh, n.local = open(self._path(n.id), "w+b"), True
            self.nodes[n.id] = n
            self.kids[parent.id][name.casefold()] = n
            fh = next(self._fhs)
            self.handles[fh] = n
            n.writers.add(fh)
            return fh

    def open(self, path):
        with self.lock:
            n = self.find(path)
            if n.is_dir:
                fail(errno.EISDIR)
            fh = next(self._fhs)
            self.handles[fh] = n
            return fh

    def release(self, fh):
        with self.lock:
            n = self.handles.pop(fh)
            if fh in n.writers:
                n.writers.discard(fh)
                if not n.deleted and not n.writers:
                    self._mark_dirty(n)

    def write(self, fh, data, offset):
        n = self.handles[fh]
        if offset + len(data) > MAX_FILE:
            fail(errno.EFBIG)

        def action(f):
            f.seek(offset)
            f.write(data)
            n.size = max(n.size, offset + len(data))
            return len(data)
        return self._change(n, fh, action)

    def truncate(self, path, length, fh=None):
        n = self.handles.get(fh) or self.find(path)
        if n.is_dir:
            fail(errno.EISDIR)
        if length > MAX_FILE:
            fail(errno.EFBIG)
        if length == n.size:
            return

        def action(f):
            f.truncate(length)
            n.size = length
        self._change(n, fh, action, keep=length > 0)

    def read(self, fh, size, offset):
        n = self.handles[fh]
        with self.lock:
            if n.local:
                if n.fh is None:
                    n.fh = open(self._path(n.id), "r+b")
                n.fh.seek(offset)
                return n.fh.read(size)
            msg_id, total = n.msg_id, n.size
        end = min(offset + size, total)
        out = bytearray()
        while offset < end:
            index = offset // BLOCK
            block = self._block(n, msg_id, index, total)
            part = block[offset - index * BLOCK:end - index * BLOCK]
            if not part:
                fail(errno.EIO)
            out += part
            offset += len(part)
        return bytes(out)

    def _block(self, n, msg_id, index, total):
        key = msg_id, index
        with n.fetch:
            with self.lock:
                if key in self._blocks:
                    self._blocks.move_to_end(key)
                    return self._blocks[key]
            start = index * BLOCK
            block = self._net("read", msg_id, start, min(BLOCK, total - start))
            with self.lock:
                self._blocks[key] = block
                while len(self._blocks) > CACHE_BLOCKS:
                    self._blocks.popitem(last=False)
            return block

    # ---- background upload -----------------------------------------------
    def pending(self):
        with self.lock:
            return sum(n.dirty for n in self.nodes.values())

    def _upload_loop(self):
        while True:
            with self.lock:
                while True:
                    if self._stop:
                        return
                    now = time.monotonic()
                    waiting = [n for n in self.nodes.values() if n.dirty and not n.writers]
                    n = min(waiting, key=lambda n: n.due, default=None)
                    if n and n.due <= now:
                        break
                    self.wake.wait(n.due - now if n else None)
                if n.fh:
                    n.fh.flush()
                gen, size, text, name = n.gen, n.size, n.record(), n.name
            try:
                self._upload(n, gen, size, text, name)
            except Exception as e:
                with self.lock:
                    n.fails += 1
                    wait = min(300, 5 * 2 ** n.fails)
                    n.due = time.monotonic() + wait
                log.error("Upload of %r failed (%r); retrying in %ds", name, e, wait)

    def _upload(self, n, gen, size, text, name):
        new = (self.backend.upload(self._path(n.id), name, text) if size
               else self.backend.post(text))  # Telegram refuses empty files
        with self.lock:
            if n.deleted or n.gen != gen:
                stale = [new]
                if n.deleted:
                    self._drop_local(n)
            else:
                stale = [m for m in (n.msg_id, *n.old_msgs) if m]
                n.msg_id, n.old_msgs, n.dirty = new, [], False
                self._drop_local(n)
                log.info("Uploaded %r (%d bytes)", name, size)
                if n.record() != text:  # renamed while uploading
                    self._net("edit", new, n.record())
        if stale:
            try:
                self.backend.delete(stale)
            except Exception as e:
                log.warning("Could not delete old messages %s: %r", stale, e)

    def drain(self, timeout=None):
        """Wait until everything is uploaded; True if it is."""
        end = None if timeout is None else time.monotonic() + timeout
        while self.pending():
            if end and time.monotonic() > end:
                return False
            time.sleep(0.02)
        return True

    def close(self):
        with self.lock:
            self._stop = True
            self.wake.notify_all()
        self._worker.join(5)
        with self.lock:
            for n in self.nodes.values():
                if n.fh:
                    n.fh.close()
                    n.fh = None
