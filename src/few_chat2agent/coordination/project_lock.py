"""Resource coordination and crash fences for cooperating Linux launchers."""

import errno
import fcntl
import json
import os
import re
import tempfile
import time
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path

from few_chat2agent.coordination.resources import (
    MISSING_DIRECTORY,
    canonical_project,
    checked_root,
    identity_matches,
    key,
    overlaps,
    path_relationship,
    root_identity,
    task_snapshot,
    valid_identity,
    verify_resource,
)
from few_chat2agent.coordination.resources import (
    execution_resources as execution_resources,
)
from few_chat2agent.coordination.resources import normalize_scopes as normalize_scopes
from few_chat2agent.coordination.resources import (
    repository_selection as repository_selection,
)
from few_chat2agent.coordination.resources import scopes_for as scopes_for
from few_chat2agent.coordination.resources import verify_snapshot as verify_snapshot
from few_chat2agent.notifications.duration import format_duration
from few_chat2agent.persistence.json_records import unique_object
from few_chat2agent.persistence.lock_records import (
    check_file,
    lock_directory,
    names_in,
    open_record,
    publish,
    sync_directory,
)
from few_chat2agent.persistence.lock_records import lock_root as lock_root
from few_chat2agent.system.bundle import bundle_root
from few_chat2agent.system.process_identity import boot_id, valid_boot_id

BUSY_EXIT = 75
UNKNOWN_EXIT = 76
RESERVATION_OPTION = "--reservation-fd"
ADMISSION_TIMEOUT = 15
ADMISSION_RETRY_INTERVAL = 0.05

HOST_CAP = "orchestration.host_max_parallel"


def host_cap_doc():
    return bundle_root() / "conf.samples/few-chat2agent.jsonc"


class ProjectBusy(Exception):
    """A project reservation or execution is already active."""


class AdmissionTimeout(ProjectBusy):
    """The internal resource admission mutex stayed busy past its deadline."""

    def __init__(self):
        super().__init__(
            f"resource admission timeout after {format_duration(ADMISSION_TIMEOUT)}"
        )


class ProjectUnknown(Exception):
    """A previous execution has not been proved quiescent."""


def require_verified_execution_profile():
    """Reserve batch launches for a future, kernel-enforced isolation profile."""
    raise ValueError(
        "Protected execution unavailable: no verified isolation profile for locks and receipts"
    )


@contextmanager
def flock_file(
    directory, name, mode=fcntl.LOCK_EX, *, resource=None, _deadline=None, _clock=None
):
    clock = time if _clock is None else _clock
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(name, flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        created = True
    except FileExistsError:
        fd = os.open(name, flags, dir_fd=directory)
        created = False
    try:
        if created:
            os.fchmod(fd, 0o600)
        check_file(os.fstat(fd))
        while True:
            if _deadline is not None and clock.monotonic() >= _deadline:
                raise AdmissionTimeout()
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN):
                    raise
                if _deadline is None:
                    raise ProjectBusy(resource or name) from error
                remaining = _deadline - clock.monotonic()
                if remaining > 0:
                    clock.sleep(min(ADMISSION_RETRY_INTERVAL, remaining))
            else:
                if _deadline is not None and clock.monotonic() >= _deadline:
                    raise AdmissionTimeout()
                break
        yield fd
    finally:
        # LOCK_UN would also release the lock for inherited copies.
        os.close(fd)


exclusive = flock_file


def resource_admission(directory, *, clock=None):
    clock = time if clock is None else clock
    return exclusive(
        directory,
        "resource-admission",
        _deadline=clock.monotonic() + ADMISSION_TIMEOUT,
        _clock=clock,
    )


def host_cap():
    from few_chat2agent.config import handoff_config

    return handoff_config.load().orchestration.host_max_parallel


@contextmanager
def host_policy(directory, cap):
    # Share the existing batch policy and slot names.
    policy = f"v2-cap-{cap}"
    with ExitStack() as held:
        with resource_admission(directory):
            for name in sorted(names_in(directory)):
                if re.match(r"(?:v[0-9]+-)?(?:cap|slot)-", name) and not re.fullmatch(
                    r"v2-(?:cap-[1-9][0-9]*|slot-(?:0|[1-9][0-9]*))", name
                ):
                    raise ProjectUnknown("Unsupported host coordination record")
                if name.startswith("v2-cap-") and name != policy:
                    try:
                        with exclusive(directory, name):
                            pass
                    except ProjectBusy as error:
                        active = name[len("v2-cap-") :]
                        raise ProjectBusy(
                            f"host parallelism policy conflict ({HOST_CAP} active={active}, "
                            f"requested={cap}). See {host_cap_doc()}"
                        ) from error
            fd = held.enter_context(flock_file(directory, policy, fcntl.LOCK_SH))
        yield fd


def try_host_slot(directory, cap, held, *, skip=()):
    for index in range(cap):
        if index in skip:
            continue
        try:
            fd = held.enter_context(exclusive(directory, f"v2-slot-{index}"))
        except ProjectBusy:
            continue
        return index, fd
    return None


@contextmanager
def host_execution(cap):
    with (
        lock_directory() as directory,
        host_policy(directory, cap) as policy_fd,
        ExitStack() as held,
    ):
        slot = try_host_slot(directory, cap, held)
        if slot is None:
            raise ProjectBusy(
                f"all {cap} host slots occupied ({HOST_CAP}). See {host_cap_doc()}"
            )
        yield policy_fd, slot[1]


def check_reservation(fd, directory, name, *, writable=True):
    received = os.fstat(fd)
    expected = os.stat(name, dir_fd=directory, follow_symlinks=False)
    check_file(received)
    check_file(expected)
    if (received.st_dev, received.st_ino) != (expected.st_dev, expected.st_ino):
        raise ValueError("Reservation belongs to a different project")
    # Linux reports an OFD's flock on its fdinfo, including for inherited FDs.
    # A separate open of the same inode is insufficient evidence of a reservation.
    with open(f"/proc/self/fdinfo/{fd}", encoding="ascii") as info:
        mode = "WRITE" if writable else "READ"
        if not any(
            line.split()[2:5] == ["FLOCK", "ADVISORY", mode]
            for line in info
            if line.startswith("lock:")
        ):
            description = "an exclusive" if writable else "a shared"
            raise ValueError(f"Reservation descriptor does not hold {description} lock")


def check_fence(directory, name):
    try:
        fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
    except FileNotFoundError:
        return
    except OSError as error:
        raise ProjectUnknown from error
    try:
        with os.fdopen(fd, "rb") as stream:
            check_file(os.fstat(stream.fileno()), single_link=False)
            previous = stream.read(128)
        current = boot_id()
    except (OSError, ValueError) as error:
        raise ProjectUnknown from error
    if previous == current or not valid_boot_id(previous):
        raise ProjectUnknown
    # A complete boot ID from a previous Linux boot cannot have surviving processes.
    try:
        os.unlink(name, dir_fd=directory)
    except FileNotFoundError:
        pass
    sync_directory(directory)


def arm_fence(project):
    """Publish a durable fence before launching anything that may write."""
    name = key(project) + ".unknown"
    with lock_directory() as directory:
        fd, path = tempfile.mkstemp(prefix=".fence-", dir=f"/proc/self/fd/{directory}")
        temporary = os.path.basename(path)
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(boot_id())
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            os.unlink(temporary, dir_fd=directory)
        sync_directory(directory)
    return name


def clear_fence(name):
    """Called under the execution lease only after the process tree is empty."""
    with lock_directory() as directory:
        os.unlink(name, dir_fd=directory)
        sync_directory(directory)


def describe_conflict(requested, mode, reserved, reserved_mode):
    return (
        f"requested scope {str(requested)!r} ({mode}), "
        f"reserved scope {str(reserved)!r} ({reserved_mode}), "
        f"relationship: {path_relationship(requested, reserved)}"
    )


@contextmanager
def resource_lease(directory, name, path, mode, other, *, shared=False):
    with ExitStack() as held:
        try:
            fd = held.enter_context(
                flock_file(directory, name, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
            )
        except ProjectBusy as error:
            reserved_mode = "rw"
            if not shared:
                try:
                    with flock_file(directory, name, fcntl.LOCK_SH) as probe_fd:
                        try:
                            fcntl.flock(probe_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            reserved_mode = "ro"
                        else:
                            reserved_mode = "unknown, released during check"
                except ProjectBusy:
                    pass
            raise ProjectBusy(
                f"{other}: {describe_conflict(path, mode, other, reserved_mode)}"
            ) from error
        yield fd


def check_resource_fences(directory, resource_key, names, *, shared=False):
    try:
        check_fence(directory, resource_key + ".unknown")
    except ProjectUnknown as error:
        raise ProjectUnknown("rw fence") from error
    prefix = resource_key + ".reader-"
    for name in names:
        if not name.startswith(prefix):
            continue
        try:
            fd = open_record(directory, name)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as error:
            raise ProjectUnknown("ro fence") from error
        try:
            previous = os.read(fd, 128)
            if not valid_boot_id(previous):
                raise ProjectUnknown("ro fence")
            if previous != boot_id():
                # Several readers may concurrently inspect a stale fence.
                try:
                    os.unlink(name, dir_fd=directory)
                except FileNotFoundError:
                    pass
                sync_directory(directory)
                continue
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                if shared:
                    continue
            # A concurrent reader may have cleared its fence before closing.
            try:
                os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise ProjectUnknown("ro fence")
        finally:
            os.close(fd)


def registered_roots(directory, names):
    for name in names:
        if not name.endswith(".root"):
            continue
        with os.fdopen(open_record(directory, name), "rb") as stream:
            data = stream.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError("Resource root record exceeds size limit")
        try:
            record = json.loads(data, object_pairs_hook=unique_object)
        except (ValueError, RecursionError) as error:
            raise ValueError("Invalid resource root record") from error
        if (
            not isinstance(record, dict)
            or record.keys() != {"type", "version", "path", "identity"}
            or record["type"] != "few-chat2agent.resource-root"
            or type(record["version"]) is not int
            or record["version"] != 1
            or not isinstance(record["path"], str)
        ):
            raise ValueError("Invalid resource root record")
        name_path, identity = record["path"], record["identity"]
        path = Path(name_path)
        if (
            not path.is_absolute()
            or str(path) != name_path
            or ".." in path.parts
            or "\0" in name_path
            or name != key(path) + ".root"
            or not valid_identity(identity)
            or len(identity) != len(path.parts)
            or any(
                pair != MISSING_DIRECTORY and any(number < 0 for number in pair)
                for pair in identity
            )
            or identity[-1] == MISSING_DIRECTORY
            or any(
                pair != MISSING_DIRECTORY and MISSING_DIRECTORY in identity[index + 1 :]
                for index, pair in enumerate(identity)
            )
        ):
            raise ValueError("Invalid resource root record")
        yield path, identity


def validate_reservation(requested):
    previous = {}
    for path, info in requested.items():
        for other, held in previous.items():
            if not overlaps(path, info["identity"], other, held["identity"]):
                continue
            if (
                held["mode"] == "ro"
                and info.get("project") == str(other)
                or info["mode"] == "ro"
                and held.get("project") == str(path)
            ):
                # One batch can contain a whole-root reader and scoped writers.
                continue
            raise ValueError(
                f"Ambiguous overlapping reservation scopes: {path}, {other}"
            )
        previous[path] = info


def check_scoped_fences(directory, path, mode, other, names, *, shared=False):
    try:
        check_resource_fences(directory, key(other), names, shared=shared)
    except ProjectUnknown as error:
        raise ProjectUnknown(
            describe_conflict(path, mode, other, str(error))
        ) from error


def check_unmapped_protection(known, names):
    # Unmapped protection records may cover an ancestor or descendant.
    mapped = {key(path) for path in known}
    for name in names:
        if (
            name.endswith(".unknown")
            or ".reader-" in name
            or re.fullmatch(r"[0-9a-f]{64}\.(?:lock|active)", name)
        ):
            if name.split(".", 1)[0] not in mapped:
                raise ProjectUnknown("Unmapped resource protection")


@contextmanager
def reserve_resources(resources, *, covered=()):
    """Acquire the complete set under a short admission lock, or release everything."""
    with lock_directory() as directory, ExitStack() as held:
        with resource_admission(directory):
            names = set(names_in(directory))
            known = dict(registered_roots(directory, names))
            requested = {
                Path(name): dict(info, identity=verify_resource(Path(name), info))
                for name, info in resources.items()
            }
            validate_reservation(requested)
            for path, info in covered:
                verify_resource(Path(path), info)
            check_unmapped_protection(known, names)
            for path, info in requested.items():
                for other, identity in known.items():
                    if path == other:
                        if not identity_matches(identity, info["identity"]):
                            check_scoped_fences(
                                directory, path, info["mode"], other, names
                            )
                            with resource_lease(
                                directory,
                                key(other) + ".lock",
                                path,
                                info["mode"],
                                other,
                            ):
                                os.unlink(key(other) + ".root", dir_fd=directory)
                            names.remove(key(other) + ".root")
                        continue
                    if overlaps(path, info["identity"], other, identity):
                        with resource_lease(
                            directory, key(other) + ".lock", path, info["mode"], other
                        ):
                            check_scoped_fences(
                                directory, path, info["mode"], other, names
                            )
            fds = {}
            for path, info in sorted(requested.items()):
                name = str(path)
                resource_key = key(path)
                shared = info["mode"] == "ro"
                fds[name] = held.enter_context(
                    resource_lease(
                        directory,
                        resource_key + ".lock",
                        path,
                        info["mode"],
                        path,
                        shared=shared,
                    )
                )
                record = resource_key + ".root"
                if record not in names:
                    publish(
                        directory,
                        record,
                        json.dumps(
                            dict(
                                type="few-chat2agent.resource-root",
                                version=1,
                                path=name,
                                identity=info["identity"],
                            )
                        ).encode(),
                    )
                if not shared:
                    with exclusive(directory, resource_key + ".active", resource=path):
                        check_scoped_fences(directory, path, info["mode"], path, names)
                else:
                    check_scoped_fences(
                        directory, path, info["mode"], path, names, shared=True
                    )
        yield fds


@contextmanager
def reserve_project(path):
    """Reserve a single primary project."""
    project = checked_root(path)
    name = str(project)
    with reserve_resources(
        {name: {"mode": "rw", "identity": root_identity(project)}}
    ) as fds:
        yield fds[name]


@contextmanager
def project_execution(
    project,
    reservation_fd=None,
    *,
    resources: dict[str, dict[str, object]] | None = None,
    resource_fds=None,
    reserved_modes: dict[str, dict[str, object]] | None = None,
):
    """Verify a borrowed reservation or acquire a complete direct reservation."""
    name = str(canonical_project(project))
    if resources is None:
        resources = task_snapshot(project)["roots"]
    if reservation_fd is None and resource_fds is None:
        with reserve_resources(resources) as fds:
            with project_execution(
                project, resources=resources, resource_fds=fds
            ) as locks:
                yield locks
        return
    if resource_fds is None:
        if set(resources) != {name}:
            raise ValueError(
                "A single reservation descriptor cannot cover external resources"
            )
        resource_fds = {name: reservation_fd}
    with lock_directory() as directory, ExitStack() as active:
        execution_fds = []
        borrowed = []
        with resource_admission(directory):
            names = set(names_in(directory))
            known = dict(registered_roots(directory, names))
            check_unmapped_protection(known, names)
            for resource, info in sorted(resources.items()):
                path = Path(resource)
                verify_resource(path, info)
                resource_key = key(path)
                shared = info["mode"] == "ro"
                coverage = reserved_modes or resources
                covering = next(
                    (
                        name
                        for name in sorted(coverage, key=len, reverse=True)
                        if (name == resource or Path(name) in path.parents)
                        and (shared or coverage[name]["mode"] == "rw")
                    ),
                    None,
                )
                if covering is None or covering not in resource_fds:
                    raise ValueError("Task resource lacks a covering reservation")
                reserved = coverage[covering]
                verify_resource(Path(covering), reserved)
                fd = resource_fds[covering]
                check_reservation(
                    fd,
                    directory,
                    key(Path(covering)) + ".lock",
                    writable=reserved["mode"] == "rw",
                )
                execution_fds.append(
                    active.enter_context(
                        resource_lease(
                            directory,
                            resource_key + ".active",
                            path,
                            info["mode"],
                            path,
                            shared=shared,
                        )
                    )
                )
                record = resource_key + ".root"
                if path in known and not identity_matches(
                    known[path], info["identity"]
                ):
                    check_scoped_fences(directory, path, info["mode"], path, names)
                    with resource_lease(
                        directory, resource_key + ".lock", path, info["mode"], path
                    ):
                        os.unlink(record, dir_fd=directory)
                    del known[path]
                    names.remove(record)
                if path not in known:
                    publish(
                        directory,
                        record,
                        json.dumps(
                            dict(
                                type="few-chat2agent.resource-root",
                                version=1,
                                path=resource,
                                identity=info["identity"],
                            )
                        ).encode(),
                    )
                    known[path] = info["identity"]
                # A covered child can have its own crash fence even if it has no reservation lock.
                for other, identity in known.items():
                    if overlaps(path, info["identity"], other, identity):
                        if other != path:
                            with resource_lease(
                                directory,
                                key(other) + ".active",
                                path,
                                info["mode"],
                                other,
                            ):
                                pass
                        check_scoped_fences(
                            directory,
                            path,
                            info["mode"],
                            other,
                            names,
                            shared=shared and other == path,
                        )
                borrowed.append(fd)
        yield tuple(dict.fromkeys(borrowed)) + tuple(execution_fds)


class ExecutionFences:
    """Keep shared reader fences live only while their supervisor is alive."""

    def __init__(self):
        self.writers = []
        self.readers = []

    def arm(self, resources):
        for name, info in resources.items():
            if info["mode"] == "rw":
                self.writers.append(arm_fence(Path(name)))
            else:
                fence = key(Path(name)) + ".reader-" + uuid.uuid4().hex
                with lock_directory() as directory:
                    self.readers.append(
                        (fence, publish(directory, fence, boot_id(), live=True))
                    )

    def clear(self):
        for name in [*self.writers, *(name for name, _ in self.readers)]:
            clear_fence(name)

    def close(self):
        for _, fd in self.readers:
            os.close(fd)
