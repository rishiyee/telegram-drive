import errno
import json
import os
import threading
import time

import pytest

from tgdrive.backend import LocalBackend
from tgdrive.drive import DriveOps
from tgdrive.store import BLOCK, Store


class Env:
    def __init__(self, tmp):
        self.tmp, self.stores = tmp, []
        self.backend = LocalBackend(tmp / "chan")
        self.start()

    def start(self, delay=0.01):
        self.store = Store(self.backend, self.tmp / "staging", delay=delay)
        self.stores.append(self.store)
        self.ops = DriveOps(self.store)

    def remount(self, drain=True, delay=0.01):
        if drain:
            assert self.store.drain(10)
        self.store.close()
        self.start(delay)

    def put(self, path, data):
        fh = self.ops.create(path, 0)
        for i in range(0, len(data), 65536):
            self.ops.write(path, data[i:i + 65536], i, fh)
        self.ops.release(path, fh)

    def get(self, path):
        fh = self.ops.open(path, 0)
        try:
            return self.ops.read(path, self.ops.getattr(path)["st_size"] + 10, 0, fh)
        finally:
            self.ops.release(path, fh)

    def messages(self):
        return list(self.backend.list())


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path)
    yield e
    for s in e.stores:
        s.close()


def code(exc):
    return exc.value.errno


def test_roundtrip_after_remount(env):
    data = os.urandom(2 * BLOCK + 123)
    env.ops.mkdir("/Docs", 0)
    env.put("/Docs/a.bin", data)
    assert env.get("/Docs/a.bin") == data
    env.remount()
    assert env.get("/docs/A.BIN") == data
    assert not list((env.tmp / "staging").iterdir())


def test_range_read_across_blocks(env):
    data = os.urandom(3 * BLOCK)
    env.put("/a", data)
    env.remount()
    fh = env.ops.open("/a", 0)
    assert env.ops.read("/a", 1000, BLOCK - 500, fh) == data[BLOCK - 500:BLOCK + 500]
    assert env.ops.read("/a", 10, 3 * BLOCK, fh) == b""


def test_partial_edit_replaces_message(env):
    data = bytearray(os.urandom(BLOCK + 50))
    env.put("/a", bytes(data))
    env.remount()
    fh = env.ops.open("/a", 0)
    env.ops.write("/a", b"HELLO", BLOCK - 2, fh)
    env.ops.release("/a", fh)
    data[BLOCK - 2:BLOCK + 3] = b"HELLO"
    env.remount()
    assert env.get("/a") == bytes(data)
    assert len(env.messages()) == 1


def test_overwrite_with_shorter(env):
    env.put("/a", b"long content")
    assert env.store.drain(10)
    fh = env.ops.open("/a", 0)
    env.ops.truncate("/a", 0, fh)
    env.ops.write("/a", b"hi", 0, fh)
    env.ops.release("/a", fh)
    env.remount()
    assert env.get("/a") == b"hi"


def test_empty_file(env):
    env.put("/empty.txt", b"")
    env.remount()
    assert env.get("/empty.txt") == b""


def test_folder_rename_is_one_edit(env):
    env.ops.mkdir("/a", 0)
    for i in range(5):
        env.put(f"/a/{i}", b"x")
    assert env.store.drain(10)
    calls, real = [], env.backend.edit
    env.backend.edit = lambda *a: (calls.append(a), real(*a))
    env.ops.rename("/a", "/b")
    assert len(calls) == 1
    env.remount()
    assert sorted(env.store.listdir("/b")) == list("01234")


def test_folder_cannot_move_into_itself(env):
    env.ops.mkdir("/a", 0)
    env.ops.mkdir("/a/b", 0)
    with pytest.raises(OSError) as e:
        env.ops.rename("/a", "/a/b/c")
    assert code(e) == errno.EINVAL


def test_case_only_rename(env):
    env.put("/a.txt", b"1")
    env.ops.rename("/a.txt", "/A.txt")
    env.remount()
    assert env.store.listdir("/") == ["A.txt"]


def test_save_by_replace_keeps_old_until_uploaded(env):
    """Office writes a temp file and renames it over the original."""
    env.put("/doc", b"old")
    env.remount(delay=60)
    env.put("/tmp1", b"new")
    env.ops.rename("/tmp1", "/doc")
    assert len(env.messages()) == 1  # old version still safe
    env.remount(drain=False)         # restart before the upload happened
    assert env.store.listdir("/") == ["doc"]
    assert env.get("/doc") == b"new"
    env.remount()
    assert env.get("/doc") == b"new"
    assert len(env.messages()) == 1


def test_delete(env):
    env.ops.mkdir("/d", 0)
    env.put("/d/a", b"1")
    assert env.store.drain(10)
    with pytest.raises(OSError) as e:
        env.ops.rmdir("/d")
    assert code(e) == errno.ENOTEMPTY
    env.ops.unlink("/d/a")
    env.ops.rmdir("/d")
    assert env.messages() == []


def test_rename_and_delete_during_upload(env):
    for final in ("rename", "delete", "write"):
        started, go, real = threading.Event(), threading.Event(), env.backend.upload

        def slow(*a):
            started.set()
            go.wait(5)
            return real(*a)
        env.backend.upload = slow
        env.put("/x", b"data")
        assert started.wait(5)
        if final == "rename":
            env.ops.rename("/x", "/y")
        elif final == "delete":
            env.ops.unlink("/x")
        else:
            fh = env.ops.open("/x", 0)
            env.ops.write("/x", b"DATA2", 0, fh)
            env.ops.release("/x", fh)
        go.set()
        time.sleep(0.2)
        env.backend.upload = real
        env.remount()
        assert env.store.listdir("/") == {"rename": ["y"], "delete": [], "write": ["x"]}[final]
        assert len(env.messages()) == len(env.store.listdir("/"))
        if final == "write":
            assert env.get("/x") == b"DATA2"
        for f in env.store.listdir("/"):
            env.ops.unlink("/" + f)


def test_failed_upload_survives_restart(env):
    real = env.backend.upload

    def broken(*a):
        raise ConnectionError("offline")
    env.backend.upload = broken
    env.put("/a", b"keep me")
    time.sleep(0.2)
    assert env.store.pending() == 1 and env.get("/a") == b"keep me"
    env.backend.upload = real
    env.remount(drain=False)
    env.remount()
    assert env.get("/a") == b"keep me"


def test_offline_errors_leave_tree_alone(env):
    env.put("/a", b"1")
    assert env.store.drain(10)

    def broken(*a):
        raise ConnectionError("offline")
    env.backend.edit = env.backend.delete = broken
    for act in (lambda: env.ops.rename("/a", "/b"), lambda: env.ops.unlink("/a")):
        with pytest.raises(OSError) as e:
            act()
        assert code(e) == errno.EIO
    assert env.store.listdir("/") == ["a"]


def test_files_posted_by_hand(env):
    src = env.tmp / "src"
    src.write_bytes(b"photo")
    env.backend.upload(src, "pic.jpg", "")
    env.backend.upload(src, "pic.jpg", "holiday")
    env.backend.post("just chatting")
    env.remount()
    names = env.store.listdir("/")
    assert len(names) == 2 and "pic.jpg" in names
    env.ops.rename("/pic.jpg", "/renamed.jpg")
    env.remount()
    assert env.get("/renamed.jpg") == b"photo"


def test_mtime_is_kept(env):
    env.put("/a", b"1")
    env.ops.utimens("/a", (0, 1_600_000_000 * 10**9))
    env.remount()
    assert env.ops.getattr("/a")["st_mtime"] == 1_600_000_000 * 10**9


def test_record_fits_a_caption(env):
    env.ops.mkdir("/" + "é" * 255, 0)
    assert len(env.messages()[0].text) < 1024
    assert json.loads(env.messages()[0].text)["tgd"] == 1
