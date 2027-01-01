"""Bind local execution to the commissioned instance and the physical database."""

import hashlib
import os
import re
from pathlib import Path

from few_chat2agent.shared import process_identity, runtime, runtime_storage


def machine_id():
    raw = Path("/etc/machine-id").read_bytes()
    if not re.fullmatch(rb"[0-9a-f]{32}\n", raw) or raw == b"0" * 32 + b"\n":
        raise ValueError("Invalid local machine identity")
    return raw


def valid_boot(boot):
    return (
        isinstance(boot, str)
        and boot != "00000000-0000-0000-0000-000000000000"
        and process_identity.valid_boot_id((boot + "\n").encode())
    )


def local_identity(path):
    if runtime.installed_data(require_claimed=True) != path.parent:
        raise ValueError("Unverified runtime binding")
    raw = process_identity.boot_id()
    if not process_identity.valid_boot_id(raw):
        raise ValueError("Invalid local boot identity")
    boot = raw.decode("ascii").removesuffix("\n")
    if not valid_boot(boot):
        raise ValueError("Invalid local boot identity")
    info = path.lstat()
    with runtime_storage.directory(path.parent) as fd:
        location = (
            os.getuid(),
            str(path),
            runtime_storage.identity(fd),
            info.st_dev,
            info.st_ino,
        )
    digest = hashlib.sha256(
        b"few-chat2agent/worker/v1\0" + machine_id() + repr(location).encode()
    )
    return digest.hexdigest(), boot


def binding(identity, boot):
    return hashlib.sha256(f"{identity}:{boot}".encode()).hexdigest()


def previous_boot(db, identity):
    row = db.execute("SELECT identity,boot,binding FROM local_worker").fetchone()
    if row is None:
        return None
    saved, boot, checksum = row
    if saved != identity or not valid_boot(boot) or checksum != binding(saved, boot):
        raise ValueError("Unverified local worker or boot association")
    return boot
