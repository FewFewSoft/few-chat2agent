"""Private checkout storage and durable per-UID ownership."""

import fcntl
import json
import os
import pwd
import stat
from contextlib import contextmanager, nullcontext
from pathlib import Path

BINDING = ".few-chat2agent-owner"
# Provisioned only by the human during commissioning after verifying quiescence.
UNCLAIMED = b'{"type": "few-chat2agent.runtime-owner", "version": 1, "checkout": null}'


class UnrestrictedOwnership(ValueError):
    """The valid binding predates or excludes null-only commissioning."""


class MissingOwnership(ValueError):
    """No binding or conflicting coordination evidence was found."""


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


def ownership_record(root, root_fd, data_fd, checkout=None, *, null_only=False):
    record = dict(
        type="few-chat2agent.runtime-owner",
        version=1,
        checkout=str(root),
        checkout_identity=identity(root_fd),
        data_identity=identity(data_fd),
    )
    if checkout is not None:
        with directory(checkout, private=False) as checkout_fd:
            record.update(
                checkout=str(checkout),
                checkout_identity=identity(checkout_fd),
                instance=str(root),
                instance_identity=identity(root_fd),
            )
    if null_only:
        record.update(backend="null", bridge="null")
    return json.dumps(record).encode()


def check_unclaimed_data(data):
    if present(data):
        with directory(data) as data_fd:
            if set(os.listdir(data_fd)) - {"manifests", "model-catalog.json"}:
                raise ValueError("Runtime ownership missing for existing data")


def data_root(
    root,
    *,
    checkout=None,
    write=False,
    confirm=None,
    require_claimed=False,
    null_only: bool | None = None,
    locked_home=None,
):
    """Lock the account for installed storage or the explicit instance itself."""
    if os.getuid() != os.geteuid() or os.getuid() == 0:
        raise ValueError("Unsafe runtime UID")
    try:
        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    except KeyError as error:
        raise ValueError("Cannot identify runtime account") from error
    if home == root or root in home.parents:
        raise ValueError("Runtime binding must be outside the checkout")
    data = root / "data"
    binding_dir = home if checkout is None else root
    with (
        directory(root, private=checkout is not None) as root_fd,
        (
            directory(home, private=False) if checkout is None else nullcontext(root_fd)
        ) as binding_fd,
    ):
        if locked_home is not None and checkout is None:
            if write or not os.path.samestat(
                os.fstat(locked_home), os.fstat(binding_fd)
            ):
                raise ValueError("Invalid locked account directory")
        else:
            fcntl.flock(binding_fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        if not os.path.samestat(
            os.fstat(binding_fd), binding_dir.lstat()
        ) or not os.path.samestat(os.fstat(root_fd), root.lstat()):
            raise ValueError("Runtime ownership directory identity changed")
        try:
            fd = os.open(
                BINDING,
                (os.O_RDWR if write else os.O_RDONLY) | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=binding_fd,
            )
        except FileNotFoundError as error:
            check_unclaimed_data(data)
            if not write or confirm is None:
                raise MissingOwnership(
                    "Runtime ownership has not been commissioned or is missing; "
                    "run setup as the human operator"
                ) from error
            if null_only and present(data):
                raise ValueError("Null-only commissioning requires absent data")
            if not confirm():
                raise ValueError("Runtime ownership commissioning cancelled")
            fd = os.open(
                BINDING,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
                dir_fd=binding_fd,
            )
            try:
                os.fchmod(fd, 0o600)
                if os.write(fd, UNCLAIMED) != len(UNCLAIMED):
                    raise OSError("Incomplete runtime ownership initialization")
                os.fsync(fd)
                os.fsync(binding_fd)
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
                info, os.stat(BINDING, dir_fd=binding_fd, follow_symlinks=False)
            ):
                raise ValueError("Runtime ownership binding identity changed")
            if record == UNCLAIMED:
                # Refuse initialization over any existing coordination evidence.
                check_unclaimed_data(data)
                if not write:
                    if require_claimed:
                        raise MissingOwnership(
                            "Runtime ownership has not been commissioned"
                        )
                    return data
                if null_only and present(data):
                    raise ValueError("Null-only commissioning requires absent data")
                if not present(data):
                    create_directory(data)
                os.fsync(root_fd)
                with directory(data) as data_fd:
                    record = ownership_record(
                        root, root_fd, data_fd, checkout, null_only=null_only
                    )
                # Serialized readers cannot observe a partial claim. A crash
                # leaving any incomplete record causes subsequent calls to refuse.
                stream.seek(0)
                stream.write(record)
                stream.truncate()
                stream.flush()
                os.fsync(stream.fileno())
                os.fsync(binding_fd)
                return data
            try:
                with directory(data) as data_fd:
                    expected = ownership_record(root, root_fd, data_fd, checkout)
                    restricted = ownership_record(
                        root, root_fd, data_fd, checkout, null_only=True
                    )
            except FileNotFoundError as error:
                raise ValueError("Bound runtime data is missing") from error
            if record == expected and null_only:
                raise UnrestrictedOwnership(
                    "Existing binding lacks null-only provider identity"
                )
            if record == restricted and null_only is False:
                raise ValueError("Use setup --null-only for this installation")
            if record not in (expected, restricted):
                raise ValueError("Conflicting or uncertain runtime ownership binding")
            if write:
                os.fsync(stream.fileno())
                os.fsync(binding_fd)
    return data
