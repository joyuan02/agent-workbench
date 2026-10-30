"""One cross-process CAS publication/collection lock, independent of user files."""

import asyncio
import os
import time
from contextlib import asynccontextmanager, contextmanager

from workbench.errors import DomainError


class StoreLock:
    def __init__(self, root):
        self.path = root / ".store.lock"
        self.file = None

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise DomainError("attachment_lock", "附件存储锁无效", 503)
        self.file = self.path.open("a+b")
        if self.file.seek(0, 2) == 0:
            self.file.write(b"0")
            self.file.flush()
        deadline = time.monotonic() + 30
        while True:
            try:
                self.file.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    self.file.close()
                    self.file = None
                    raise DomainError("attachment_busy", "附件存储忙，请稍后重试", 503) from None
                time.sleep(0.05)

    def release(self):
        if self.file is not None:
            try:
                self.file.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
            finally:
                self.file.close()
                self.file = None


@contextmanager
def guard(root):
    lock = StoreLock(root)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


@asynccontextmanager
async def async_guard(root):
    lock = StoreLock(root)
    pending = asyncio.create_task(asyncio.to_thread(lock.acquire))
    try:
        await asyncio.shield(pending)
    except BaseException:
        try:
            await pending
        finally:
            lock.release()
        raise
    try:
        yield
    finally:
        lock.release()
