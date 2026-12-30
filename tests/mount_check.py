"""Exercise a real mounted drive. Needs WinFsp, so CI runs it.

python tests/mount_check.py source        mount the demo from source, check, unmount, remount
python tests/mount_check.py attached T    check a demo drive the packaged app has mounted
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
    return big


def verify(root, big):
    assert sorted(os.listdir(root)) == ["Renamed", "copy.bin"]
    assert sorted(os.listdir(root / "Renamed")) == ["Nested", "big.bin", "note.txt"]
    assert (root / "Renamed" / "note.txt").read_text() == "new version"
    assert (root / "Renamed" / "Nested" / "win.ini").read_bytes() == \
        Path(r"C:\Windows\win.ini").read_bytes()
    assert (root / "copy.bin").read_bytes() == (root / "Renamed" / "big.bin").read_bytes() == big


class Mounted:
    def __enter__(self):
        letter = service.free_letters()[0]
        self.session = service.Session(demo=True)
        self.thread = threading.Thread(target=self.session.serve, args=(letter,), daemon=True)
        self.thread.start()
        wait(f"{letter}: mounted", lambda: os.path.exists(f"{letter}:\\"))
        return Path(f"{letter}:\\")

    def __exit__(self, *_):
        assert self.session.unmount(self.thread), "did not unmount"
        self.session.close()
        print("ok: unmounted", flush=True)


if __name__ == "__main__":
    faulthandler.dump_traceback_later(150, exit=True)
    if sys.argv[1] == "attached":
        drive = Path(f"{sys.argv[2]}:\\")
        wait("app mounted its drive", lambda: os.path.exists(drive))
        verify(drive, exercise(drive))
    else:
        with Mounted() as drive:
            content = exercise(drive)
        with Mounted() as drive:
            verify(drive, content)
    print("ALL OK", flush=True)
    os._exit(0)
