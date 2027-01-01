"""Explicit human purge of a checkout's private data, without history parsing."""

import fcntl
import os
import stat
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path

from few_chat2agent.shared import endpoint, runtime_storage


def mount_id(fd):
    for line in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
        if line.startswith("mnt_id:"):
            return int(line.split()[1])
    raise ValueError("Cannot verify data mount identity")


@contextmanager
def child_directory(parent, name, mount, info):
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        actual = os.fstat(fd)
        if (
            not os.path.samestat(info, actual)
            or actual.st_uid != os.getuid()
            or mount_id(fd) != mount
        ):
            raise ValueError(f"Unsafe purge directory or mount: {name}")
        yield fd
    finally:
        os.close(fd)


def lease_name(name):
    return (
        name in ("resource-admission", "supervisor", "lock", "delivery")
        or name.endswith((".lock", ".active"))
        or name.startswith(("v2-cap-", "v2-slot-"))
    )


def hold_leases(directory, mount, held):
    for name in os.listdir(directory):
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            with child_directory(directory, name, mount, info) as child:
                hold_leases(child, mount, held)
        elif stat.S_ISREG(info.st_mode) and lease_name(name):
            fd = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
            )
            held.callback(os.close, fd)
            if not os.path.samestat(info, os.fstat(fd)):
                raise ValueError(f"Data lease changed before purge: {name}")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ValueError(
                    f"Active data lease: {name}; stop all work before purge"
                ) from error


def empty_directory(directory, mount):
    for name in os.listdir(directory):
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            with child_directory(directory, name, mount, info) as child:
                empty_directory(child, mount)
                if not os.path.samestat(
                    os.fstat(child),
                    os.stat(name, dir_fd=directory, follow_symlinks=False),
                ):
                    raise ValueError(f"Purge directory changed: {name}")
                os.rmdir(name, dir_fd=directory)
        else:
            # Unlink only the directory entry, never follow symbolic links.
            os.unlink(name, dir_fd=directory)
    os.fsync(directory)


@contextmanager
def prepared_purge(data, *, external=False):
    """Call under the human account directory lock, before component mutation."""
    if not os.path.lexists(data):
        yield lambda: None
        return
    with ExitStack() as held:
        root = held.enter_context(runtime_storage.directory(data.parent, private=False))
        directory = held.enter_context(runtime_storage.directory(data))
        mount = mount_id(directory)
        if mount != mount_id(root):
            raise ValueError(f"Refusing mounted data directory: {data}")
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError(
                "Data directory is in use; stop all work before purge"
            ) from error
        hold_leases(directory, mount, held)
        names = set(os.listdir(directory))
        # A stopped service can leave durable claims and detached workers.
        # Offline administration cannot certify the database's quiescence.
        if names & {"execution", endpoint.SOCKET, endpoint.WITNESS} or any(
            name.startswith(endpoint.DATABASE) for name in names
        ):
            raise ValueError("Cannot verify offline quiescence of control plane data")
        if "SELFCARE" in names:
            if external:
                raise ValueError("Cannot verify maintenance state for this runtime")
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    str(data.parent / "convention/opt-ins/selfcare.py"),
                    "status",
                ],
                capture_output=True,
                timeout=3,
            )
            if result.returncode:
                raise ValueError("Resolve active maintenance before purging data")

        def purge():
            if not os.path.samestat(os.fstat(directory), data.lstat()):
                raise ValueError("Data directory changed before purge")
            empty_directory(directory, mount)
            if os.listdir(directory):
                raise ValueError("Data appeared during purge")

        yield purge
