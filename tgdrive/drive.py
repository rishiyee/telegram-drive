"""Presents a Store as a Windows drive through WinFsp."""
import stat

TOTAL = 1 << 40  # Telegram reports no quota, so show a nominal 1 TB
BSIZE = 4096


class DriveOps:
    use_ns = True

    def __init__(self, store, exit_mount=None):
        self.store, self.exit_mount, self.stopping = store, exit_mount, False

    def getattr(self, path, fh=None):
        if self.stopping:
            self.exit_mount()
        n = self.store.handles.get(fh) or self.store.find(path)
        t = n.mtime * 10**9
        mode = stat.S_IFDIR | 0o777 if n.is_dir else stat.S_IFREG | 0o777
        return {"st_mode": mode, "st_nlink": 1, "st_size": n.size,
                "st_mtime": t, "st_atime": t, "st_ctime": t, "st_birthtime": t}

    def readdir(self, path, fh):
        return [".", "..", *self.store.listdir(path)]

    def statfs(self, path):
        free = max(0, TOTAL - self.store.used()) // BSIZE
        return {"f_bsize": BSIZE, "f_frsize": BSIZE, "f_blocks": TOTAL // BSIZE,
                "f_bfree": free, "f_bavail": free, "f_namemax": 255}

    def create(self, path, mode, fi=None):
        return self.store.create(path)

    def open(self, path, flags):
        return self.store.open(path)

    def read(self, path, size, offset, fh):
        return self.store.read(fh, size, offset)

    def write(self, path, data, offset, fh):
        return self.store.write(fh, data, offset)

    def truncate(self, path, length, fh=None):
        self.store.truncate(path, length, fh)

    def release(self, path, fh):
        self.store.release(fh)

    def unlink(self, path):
        self.store.unlink(path)

    def mkdir(self, path, mode):
        self.store.mkdir(path)

    def rmdir(self, path):
        self.store.rmdir(path)

    def rename(self, old, new):
        self.store.rename(old, new)

    def utimens(self, path, times=None):
        if times:
            self.store.set_mtime(path, times[1] // 10**9)

    def chmod(self, path, mode):
        return 0  # Windows attributes are not stored

    def chown(self, path, uid, gid):
        return 0

