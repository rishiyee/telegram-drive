"""Exercise a real mounted drive. Needs WinFsp, so CI runs it.

python tests/mount_check.py source        mount the demo from source, check, unmount, remount
python tests/mount_check.py attached T    check a demo drive the packaged app has mounted

Files are always used from a separate process, as Explorer does. Within one process, calls
such as os.utime hold the GIL that the mount needs to answer them, and both would hang.
"""
import faulthandler
import hashlib
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tgdrive import service  # noqa: E402

STAGING = Path(tempfile.gettempdir()) / "telegram-drive-demo" / "staging"


def wait(what, test, seconds=30):
    end = time.monotonic() + seconds
    while not test():
        assert time.monotonic() < end, f"timed out: {what}"
        time.sleep(0.1)
    print("ok:", what, flush=True)


def exercise(root):
    big = os.urandom(5 * 1024 * 1024 + 77)
    (root / "Docs" / "Nested").mkdir(parents=True)
    (root / "Docs" / "big.bin").write_bytes(big)
    assert (root / "Docs" / "big.bin").read_bytes() == big
    with open(root / "Docs" / "note.txt", "w") as f:
        f.write("one\n")
    with open(root / "Docs" / "note.txt", "a") as f:
        f.write("two\n")
    (root / "empty.txt").touch()
    print("ok: write and read", flush=True)
    wait("uploads finish", lambda: not any(STAGING.iterdir()))
    assert (root / "Docs" / "big.bin").read_bytes() == big
    with open(root / "Docs" / "big.bin", "r+b") as f:
        f.seek(1_000_000)
        f.write(b"changed")
    big = big[:1_000_000] + b"changed" + big[1_000_007:]
    assert (root / "Docs" / "big.bin").read_bytes() == big
    print("ok: read back and edit after upload", flush=True)
    (root / "Docs").rename(root / "Renamed")
    (root / "save.tmp").write_text("new version")
    os.replace(root / "save.tmp", root / "Renamed" / "note.txt")
    os.utime(root / "Renamed" / "note.txt", (1_600_000_000, 1_600_000_000))
    assert int((root / "Renamed" / "note.txt").stat().st_mtime) == 1_600_000_000
    print("ok: rename, replace, timestamps", flush=True)
    # The same copy, move and delete paths people use from the shell.
    subprocess.run(["powershell", "-NoProfile", "-Command", f"""
        $ErrorActionPreference = 'Stop'
        Copy-Item '{root}Renamed\\big.bin' '{root}copy.bin'
        Copy-Item 'C:\\Windows\\win.ini' '{root}win.ini'
        Move-Item '{root}win.ini' '{root}Renamed\\Nested\\win.ini'
        Remove-Item '{root}empty.txt'
        if ((Get-FileHash '{root}copy.bin').Hash -ne '{hashlib.sha256(big).hexdigest()}') {{ throw 'bad copy' }}
        """], check=True, timeout=60)
    print("ok: PowerShell copy, move, delete, hash", flush=True)
    wait("uploads finish", lambda: not any(STAGING.iterdir()))
    return hashlib.sha256(big).hexdigest()


def verify(root, digest):
    assert sorted(os.listdir(root)) == ["Renamed", "copy.bin"]
    assert sorted(os.listdir(root / "Renamed")) == ["Nested", "big.bin", "note.txt"]
    assert (root / "Renamed" / "note.txt").read_text() == "new version"
    assert (root / "Renamed" / "Nested" / "win.ini").read_bytes() == \
        Path(r"C:\Windows\win.ini").read_bytes()
    for path in (root / "copy.bin", root / "Renamed" / "big.bin"):
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    print("ok: contents verified", flush=True)


class Mounted:
    def __enter__(self):
        letter = service.free_letters()[0]
        self.session = service.Session(demo=True)
        self.thread = threading.Thread(target=self.session.serve, args=(letter,), daemon=True)
        self.thread.start()
        wait(f"{letter}: mounted", lambda: os.path.exists(f"{letter}:\\"))
        return letter

    def __exit__(self, *_):
        assert self.session.unmount(self.thread), "did not unmount"
        self.session.close()
        print("ok: unmounted", flush=True)


if __name__ == "__main__":
    faulthandler.dump_traceback_later(90 if sys.argv[1] == "attached" else 200, exit=True)
    if sys.argv[1] == "attached":
        drive = Path(f"{sys.argv[2]}:\\")
        wait("app mounted its drive", lambda: os.path.exists(drive))
        if len(sys.argv) == 4:
            verify(drive, sys.argv[3])
        else:
            digest = exercise(drive)
            verify(drive, digest)
            (STAGING.parent / "digest").write_text(digest)
    else:
        def child(*args):
            subprocess.run([sys.executable, __file__, "attached", *args], check=True, timeout=100)
        with Mounted() as letter:
            child(letter)
        with Mounted() as letter:
            child(letter, (STAGING.parent / "digest").read_text())
    print("ALL OK", flush=True)
    os._exit(0)
