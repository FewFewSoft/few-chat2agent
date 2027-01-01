"""Private service endpoint in the commissioned data directory."""

import fcntl
import os
import socket
import stat
from contextlib import contextmanager
from pathlib import Path

from few_chat2agent.shared import runtime_storage

SOCKET = "control.sock"
WITNESS = ".control.sock.identity"
DATABASE = "control.sqlite3"


def notify_ready():
    """Send a one-way systemd notification without binding an endpoint."""
    address = os.environ.get("NOTIFY_SOCKET")
    if address:
        if address.startswith("@"):
            address = "\0" + address[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
            sender.sendto(b"READY=1", address)


def verify(path, *, links=2):
    info = path.lstat()
    if (
        not stat.S_ISSOCK(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_nlink != links
    ):
        raise ValueError("Unsafe service socket")
    if links == 2 and not os.path.samestat(info, path.with_name(WITNESS).lstat()):
        raise ValueError("Unverified socket identity")
    return info


def connect(path, *, timeout=20):
    with runtime_storage.directory(path.parent):
        info = verify(path)
        client = socket.socket(socket.AF_UNIX)
        try:
            client.settimeout(timeout)
            client.connect(str(path))
            if not os.path.samestat(info, verify(path)):
                raise ValueError("Socket replaced during connection")
            return client
        except BaseException:
            client.close()
            raise


def remove_stale(path, expected=None):
    info = verify(path)
    if expected is not None and not os.path.samestat(info, expected):
        raise ValueError("Socket replaced during service lifetime")
    try:
        connect(path).close()
    except ConnectionRefusedError:
        pass
    else:
        raise ValueError("Service socket is live")
    # A bound socket can refuse connections before listen(). Check the
    # kernel table as well. Cooperating servers bind the canonical path.
    with open("/proc/net/unix", "rb") as table:
        for line in table:
            fields = line.rstrip(b"\n").split(None, 7)
            if len(fields) == 8 and fields[7] == os.fsencode(path):
                raise ValueError("Socket still bound")
    if not os.path.samestat(info, verify(path)):
        raise ValueError("Socket changed during cleanup")
    path.unlink()
    path.with_name(WITNESS).unlink()


def validate_layout(data, fd):
    names = set(os.listdir(fd))
    for directory in names & {"execution", "backups"}:
        with runtime_storage.directory(data / directory):
            pass
        names.remove(directory)
    if "SELFCARE" in names:
        info = (data / "SELFCARE").lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or info.st_mode & 0o022
        ):
            raise ValueError("Unsafe SELFCARE marker")
        names.remove("SELFCARE")
    files = {DATABASE, DATABASE + "-wal", DATABASE + "-shm", DATABASE + "-journal"}
    if (
        names
        - files
        - {
            SOCKET,
            WITNESS,
            "manifests",
            "desktop-commander",
            "model-catalog.json",
            "quota.json",
        }
    ):
        raise ValueError("Unverified legacy runtime data")
    if DATABASE not in names and names & files:
        raise ValueError("Orphaned database files")
    for name in names & files:
        info = (data / name).lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise ValueError("Unsafe database file")
    return names


@contextmanager
def namespace(data: Path, *, inspect_only=False):
    with runtime_storage.directory(data) as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("Service already running") from error
        names = validate_layout(data, fd)
        if inspect_only and names & {
            DATABASE + "-wal",
            DATABASE + "-shm",
            DATABASE + "-journal",
            SOCKET,
            WITNESS,
        }:
            raise ValueError("Unverified offline control-plane state")
        if SOCKET in names:
            remove_stale(data / SOCKET)
        elif WITNESS in names:
            raise ValueError("Orphaned socket identity")
        yield


@contextmanager
def listener(data):
    path = data / SOCKET
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        path.chmod(0o600)
        info = verify(path, links=1)
        os.link(path, data / WITNESS, follow_symlinks=False)
        try:
            server.listen()
            yield server
        finally:
            server.close()
            remove_stale(path, info)
