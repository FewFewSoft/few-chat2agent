"""Bounded reads and immutable atomic JSON record publication."""

import json
import os
import stat
import tempfile
from pathlib import Path


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate manifest key: {key}")
        result[key] = value
    return result


def read_json(raw):
    try:
        return json.loads(raw, object_pairs_hook=unique_object)
    except RecursionError as error:
        raise ValueError("Batch JSON nesting is too deep") from error


def read_text(path, *, limit, private=False):
    flags = os.O_RDONLY | os.O_NONBLOCK
    if private:
        flags |= os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Expected a regular file")
        if private and (
            info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise ValueError("Unsafe batch state file")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Batch input exceeds size limit")
    return data.decode("utf-8")


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_state(path, state, *, replace=False):
    """Durably publish JSON; only explicit presentation snapshots may be replaced."""
    payload = (json.dumps(state, allow_nan=False) + "\n").encode("utf-8")
    path = Path(path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("Unsafe batch state directory")
        fd, temporary = tempfile.mkstemp(
            prefix=".batch-", dir=f"/proc/self/fd/{directory}"
        )
        name = os.path.basename(temporary)
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            if replace:
                os.replace(name, path.name, src_dir_fd=directory, dst_dir_fd=directory)
            else:
                os.link(name, path.name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            try:
                os.unlink(name, dir_fd=directory)
            except FileNotFoundError:
                pass
        os.fsync(directory)
    finally:
        os.close(directory)
