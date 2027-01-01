"""Offer the native Desktop Commander shell preference during human setup."""

import json
import os
import stat
import sys
from pathlib import Path

from few_chat2agent.deployment.systemd import (
    read_regular,
    render_unit,
    setup_color,
    setup_success,
)
from few_chat2agent.shared.config.common import unique
from few_chat2agent.shared.file_operations import atomic_write

RECOMMENDED = "/bin/sh"
CONFIG_LIMIT = 4 * 1024 * 1024


def read_config(path):
    if path.parent.is_symlink():
        raise ValueError("Config directory is a symbolic link")
    if not path.parent.exists():
        return None, None
    parent = path.parent.stat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid():
        raise ValueError("Config directory is not owned by this user")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None, None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or info.st_mode & 0o022
        ):
            raise ValueError("Unsafe Desktop Commander configuration")
        raw = stream.read(CONFIG_LIMIT + 1)
        if fingerprint(os.fstat(stream.fileno())) != fingerprint(info):
            raise ValueError("Configuration changed during read")
        if len(raw) > CONFIG_LIMIT:
            raise ValueError("Desktop Commander configuration exceeds size limit")
    config = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(config, dict):
        raise ValueError("Expected a JSON object")
    return config, info


def confirm():
    print(
        setup_color(
            "⚠️ Desktop Commander: a login shell may override the prepared PATH.",
            "93",
            stream=sys.stderr,
        ),
        file=sys.stderr,
    )
    if not sys.stdin.isatty():
        print(
            f"   Recommended default shell: {RECOMMENDED} (interactive setup required).",
            file=sys.stderr,
        )
        return False
    try:
        answer = (
            input(setup_color("Configure /bin/sh as the default shell? [Y/n] ", "93"))
            .strip()
            .lower()
        )
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in ("", "y", "yes")


def identity(info):
    return info.st_dev, info.st_ino


def fingerprint(info):
    return (
        *identity(info),
        info.st_mode,
        info.st_uid,
        info.st_gid,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def update_existing(path, expected):
    # Desktop Commander 0.3.9 uses proper-lockfile's directory lock. Hold it
    # only around the immediate read/replace, never while prompting. Do not
    # recover or remove a lock held by another process.
    lock = path.with_name(path.name + ".lock")
    lock.mkdir(mode=0o700)
    owned = identity(lock.lstat())
    try:
        config, info = read_config(path)
        if config is None or info is None:
            raise ValueError("Configuration disappeared during confirmation")
        if config.get("defaultShell") == RECOMMENDED:
            return
        if config.get("defaultShell") != expected:
            raise ValueError("Default shell changed during confirmation; rerun setup")
        config["defaultShell"] = RECOMMENDED
        data = (
            json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        ).encode()
        directory = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if identity(lock.lstat()) != owned or fingerprint(
                path.lstat()
            ) != fingerprint(info):
                raise ValueError("Configuration changed during setup")
            atomic_write(
                path, data, directory, stat.S_IMODE(info.st_mode), group=info.st_gid
            )
        finally:
            os.close(directory)
    finally:
        try:
            if identity(lock.lstat()) == owned:
                lock.rmdir()
        except FileNotFoundError:
            pass


def configure_default_shell(home, unit, *, initial_only=False, existing_only=False):
    """Return whether the managed unit should supply the recommended initial SHELL."""
    path = Path(home) / ".claude-server-commander" / "config.json"
    original, _ = read_regular(unit, "service file")
    previously_selected = original == os.fsencode(
        render_unit(home, recommended_shell=True)
    )
    try:
        config, _ = read_config(path)
        if config is None:
            # Do not seed a partial native config: Desktop Commander must create
            # its own complete defaults, including its command restrictions.
            if previously_selected or existing_only:
                return True
            if confirm():
                setup_success(
                    "Desktop Commander will initialize its default shell to /bin/sh on first start."
                )
                return True
            return False
        if not initial_only and config.get("defaultShell") != RECOMMENDED and confirm():
            update_existing(path, config.get("defaultShell"))
            print(setup_color("✅ Desktop Commander default shell: /bin/sh", "92"))
        return previously_selected
    except (OSError, ValueError, RecursionError, RuntimeError) as error:
        print(
            setup_color(
                f"⚠️ Desktop Commander shell configuration unchanged: {error}",
                "93",
                stream=sys.stderr,
            ),
            file=sys.stderr,
        )
        return previously_selected
