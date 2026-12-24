"""Private checkout storage and durable per-UID ownership."""

import fcntl
import json
import os
import pwd
import stat
from contextlib import contextmanager
from pathlib import Path

BINDING = ".few-chat2agent-owner"
# Provisioned only by the human during commissioning after verifying quiescence.
UNCLAIMED = b'{"type": "few-chat2agent.runtime-owner", "version": 1, "checkout": null}'


@contextmanager
def directory(path, *, private=True):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        mode = stat.S_IMODE(info.st_mode)
        if (
            path.resolve(strict=True) != path
            or not os.path.samestat(info, path.lstat())
            or info.st_uid != os.getuid()
            or (mode != 0o700 if private else mode & 0o022)
        ):
            raise ValueError(f"Unsafe runtime directory: {path}")
        yield fd
    finally:
        os.close(fd)


def present(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def create_directory(path):
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    else:
        fd = os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError(f"Unsafe new runtime directory: {path}")
            os.chmod(f"/proc/self/fd/{fd}", 0o700)
        finally:
            os.close(fd)
    with directory(path) as fd:
        os.fsync(fd)
    with directory(path.parent, private=False) as parent_fd:
        os.fsync(parent_fd)


def identity(fd):
    info = os.fstat(fd)
    return [info.st_dev, info.st_ino]


def ownership_record(root, root_fd, data_fd):
    return json.dumps(
        dict(
            type="few-chat2agent.runtime-owner",
            version=1,
            checkout=str(root),
            checkout_identity=identity(root_fd),
            data_identity=identity(data_fd),
        )
    ).encode()


def check_unclaimed_data(data):
    if present(data):
        with directory(data) as data_fd:
            if set(os.listdir(data_fd)) - {"manifests", "model-catalog.json"}:
                raise ValueError("Runtime ownership missing for existing data")


def data_root(root, *, write=False, confirm=None):
    """Serialize initial ownership on the canonical account home directory."""
    if os.getuid() != os.geteuid() or os.getuid() == 0:
        raise ValueError("Unsafe runtime UID")
    try:
        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    except KeyError as error:
        raise ValueError("Cannot identify runtime account") from error
    if home == root or root in home.parents:
        raise ValueError("Runtime binding must be outside the checkout")
    data = root / "data"
    with (
        directory(home, private=False) as home_fd,
        directory(root, private=False) as root_fd,
    ):
        fcntl.flock(home_fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        if not os.path.samestat(
            os.fstat(home_fd), home.lstat()
        ) or not os.path.samestat(os.fstat(root_fd), root.lstat()):
            raise ValueError("Runtime ownership directory identity changed")
        try:
            fd = os.open(
                BINDING,
                (os.O_RDWR if write else os.O_RDONLY) | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=home_fd,
            )
        except FileNotFoundError as error:
            if not write or confirm is None:
                raise ValueError(
                    "Runtime ownership has not been commissioned or is missing; "
                    "run setup as the human operator"
                ) from error
            check_unclaimed_data(data)
            if not confirm():
                raise ValueError("Runtime ownership commissioning cancelled")
            fd = os.open(
                BINDING,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
                dir_fd=home_fd,
            )
            try:
                os.fchmod(fd, 0o600)
                if os.write(fd, UNCLAIMED) != len(UNCLAIMED):
                    raise OSError("Incomplete runtime ownership initialization")
                os.fsync(fd)
                os.fsync(home_fd)
                os.lseek(fd, 0, os.SEEK_SET)
            except BaseException:
                os.close(fd)
                raise
        with os.fdopen(fd, "r+b" if write else "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1
            ):
                raise ValueError("Unsafe runtime ownership binding")
            record = stream.read(32769)
            if not os.path.samestat(
                info, os.stat(BINDING, dir_fd=home_fd, follow_symlinks=False)
            ):
                raise ValueError("Runtime ownership binding identity changed")
            if record == UNCLAIMED:
                # Refuse initialization over any existing coordination evidence.
                check_unclaimed_data(data)
                if not write:
                    return data
                if not present(data):
                    create_directory(data)
                os.fsync(root_fd)
                with directory(data) as data_fd:
                    record = ownership_record(root, root_fd, data_fd)
                # Serialized readers cannot observe a partial claim. A crash
                # leaving any incomplete record causes subsequent calls to refuse.
                stream.seek(0)
                stream.write(record)
                stream.truncate()
                stream.flush()
                os.fsync(stream.fileno())
                os.fsync(home_fd)
                return data
            try:
                with directory(data) as data_fd:
                    expected = ownership_record(root, root_fd, data_fd)
            except FileNotFoundError as error:
                raise ValueError("Bound runtime data is missing") from error
            if record != expected:
                raise ValueError("Conflicting or uncertain runtime ownership binding")
            if write:
                os.fsync(stream.fileno())
                os.fsync(home_fd)
    return data
