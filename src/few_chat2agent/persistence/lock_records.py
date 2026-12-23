"""Private coordination record storage pinned by directory descriptors."""

import fcntl
import os
import stat
import tempfile
from contextlib import contextmanager

from few_chat2agent.system import runtime_context


def lock_root():
    return runtime_context.coordination_path("locks")


@contextmanager
def lock_directory():
    if (runtime := runtime_context.bind()) is not None:
        runtime.check()
    created = False
    try:
        lock_root().mkdir(mode=0o700)
        created = True
    except FileExistsError:
        pass
    fd = os.open(lock_root(), os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Unsafe project lock directory")
        if created:
            os.chmod(f"/proc/self/fd/{fd}", 0o700)
        if stat.S_IMODE(os.fstat(fd).st_mode) != 0o700:
            raise ValueError("Unsafe project lock directory permissions")
        yield fd
    finally:
        os.close(fd)


def check_file(info, *, single_link=True):
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
        or single_link
        and info.st_nlink != 1
    ):
        raise ValueError("Unsafe project lock file")


def sync_directory(directory):
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY, dir_fd=directory)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(directory, name, payload, *, live=False):
    """Publish an immutable record, optionally keeping its writer lease open."""
    fd, path = tempfile.mkstemp(prefix=".coord-", dir=f"/proc/self/fd/{directory}")
    temporary = os.path.basename(path)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(os.dup(fd), "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if live:
            fcntl.flock(fd, fcntl.LOCK_EX)
        os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        sync_directory(directory)
        return os.dup(fd) if live else None
    finally:
        os.close(fd)
        os.unlink(temporary, dir_fd=directory)


def names_in(directory):
    return os.listdir(f"/proc/self/fd/{directory}")


def open_record(directory, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        check_file(os.fstat(fd), single_link=False)
        return fd
    except BaseException:
        os.close(fd)
        raise
