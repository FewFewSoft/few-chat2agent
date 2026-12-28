"""Atomic registry storage and delivery ordering under the registry lock."""

import fcntl
import json
import math
import os
import re
import stat
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

from few_chat2agent.notifications.labels import clean, task_label
from few_chat2agent.system import runtime_context


def registry_root():
    return registry_path(write=False)


class IncompatibleRegistry(ValueError):
    """An unsupported coordination record prevents safe task admission."""


def registry_path(*, write):
    try:
        return runtime_context.coordination_path("tasks", write=write)
    except (OSError, ValueError) as error:
        raise IncompatibleRegistry(f"Unsafe task registry storage: {error}") from error


def checked_open(directory, name, flags, *, create=False):
    flags |= os.O_NOFOLLOW | os.O_NONBLOCK
    if create:
        try:
            fd = os.open(name, flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        except FileExistsError:
            pass
        else:
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                os.close(fd)
                raise
            return fd
    fd = os.open(name, flags, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if (
            info.st_uid != os.getuid()
            or not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o077
        ):
            raise IncompatibleRegistry("Unsafe registry file")
    except (OSError, ValueError):
        os.close(fd)
        raise
    return fd


@contextmanager
def registry_directory(*, write):
    if (runtime := runtime_context.bind()) is not None:
        runtime.check()
    path = registry_path(write=write)
    try:
        directory = os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise
    except OSError as error:
        raise IncompatibleRegistry(
            "Cannot inspect the task registry directory"
        ) from error
    try:
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise IncompatibleRegistry("Unsafe registry directory")
        yield directory
    finally:
        os.close(directory)


@contextmanager
def locked_registry(*, write, nonblocking=False):
    with registry_directory(write=write) as directory:
        try:
            lock = checked_open(
                directory, "lock", os.O_RDWR if write else os.O_RDONLY, create=write
            )
        except FileNotFoundError as error:
            if not os.path.lexists(f"/proc/self/fd/{directory}/tasks.json"):
                raise
            raise IncompatibleRegistry(
                "Task state exists without a registry lock"
            ) from error
        except OSError as error:
            raise IncompatibleRegistry(
                "Cannot inspect the task registry lock"
            ) from error
        try:
            try:
                mode = fcntl.LOCK_EX if write else fcntl.LOCK_SH
                fcntl.flock(lock, mode | (fcntl.LOCK_NB if nonblocking else 0))
            except OSError as error:
                raise IncompatibleRegistry("Cannot lock the task registry") from error
            yield directory, read_state(directory)
        finally:
            os.close(lock)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise IncompatibleRegistry("Duplicate registry field")
        result[key] = value
    return result


def read_state(directory):
    try:
        with os.fdopen(checked_open(directory, "tasks.json", os.O_RDONLY)) as stream:
            state = json.load(stream, object_pairs_hook=unique_object)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as error:
        raise IncompatibleRegistry("Invalid registry data") from error
    if (
        not isinstance(state, dict)
        or state.keys() != {"type", "version", "tasks"}
        or state["type"] != "few-chat2agent.task-registry"
        or type(state["version"]) is not int
        or state["version"] != 1
        or not isinstance(state["tasks"], dict)
    ):
        raise IncompatibleRegistry("Invalid registry type or version")
    state = state["tasks"]
    for token, task in state.items():
        if not re.fullmatch("[0-9a-f]{32}", token) or not isinstance(task, dict):
            raise IncompatibleRegistry("Invalid registry entry")
        if (
            task.get("mode") not in ("Manual", "Codex")
            or type(task.get("started")) not in (int, float)
            or not 0 <= task["started"] <= 1e12
            or not math.isfinite(task["started"])
            or not all(isinstance(task.get(k), str) for k in ("project", "label"))
        ):
            raise IncompatibleRegistry("Invalid registry entry")
        if task["mode"] == "Codex" and (
            type(task.get("pid")) is not int
            or task["pid"] <= 0
            or not isinstance(task.get("identity"), list)
            or len(task["identity"]) != 2
            or not all(isinstance(item, str) and item for item in task["identity"])
        ):
            raise IncompatibleRegistry("Invalid process identity")
        # Never echo control characters from a damaged or hand-edited registry.
        task["project"] = clean(task["project"], 80)
        task["label"] = task_label(task["label"])
        fields = {
            "started",
            "project",
            "label",
            "mode",
            "finished",
            "exit_code",
            "cancelled",
            "uncertain",
            "outcome",
        }
        if task["mode"] == "Codex":
            fields.update(
                (
                    "pid",
                    "identity",
                    "scope",
                    "batch_id",
                    "supervised",
                    "abort",
                    "quota_wait",
                )
            )
        if (
            task.keys() - fields
            or task.get("uncertain")
            and "finished" in task
            or any(
                type(task[key]) is not bool
                for key in ("supervised", "abort", "cancelled", "uncertain")
                if key in task
            )
            or "quota_wait" in task
            and task["quota_wait"] not in ("waiting", "cancelled")
            or "scope" in task
            and (
                not isinstance(task["scope"], list)
                or len(task["scope"]) != 2
                or not all(isinstance(item, str) for item in task["scope"])
                or not re.fullmatch("[0-9a-f]{32}", task["scope"][0])
                or not Path(task["scope"][1]).is_absolute()
                or str(Path(task["scope"][1])) != task["scope"][1]
                or ".." in Path(task["scope"][1]).parts
                or "\0" in task["scope"][1]
            )
            or "scope" in task
            and "batch_id" not in task
            or "scope" not in task
            and "batch_id" in task
            and task["batch_id"] is None
            or task.get("batch_id") is not None
            and (
                not isinstance(task["batch_id"], str)
                or not re.fullmatch("[0-9a-f]{32}", task["batch_id"])
            )
            or "finished" in task
            and (
                type(task["finished"]) not in (int, float)
                or not 0 <= task["finished"] <= 1e12
                or type(task.get("exit_code")) is not int
                or not task.get("scope")
                and "outcome" not in task
            )
            or "outcome" in task
            and (
                "finished" not in task
                or task.get("uncertain") is not False
                or type(task.get("cancelled")) is not bool
                or not isinstance(task["outcome"], str)
                or (task["outcome"] == "cancelled") != task["cancelled"]
                or task["outcome"]
                not in (
                    "succeeded",
                    "warning",
                    "partial",
                    "blocked",
                    "failed",
                    "aborted",
                    "cancelled",
                    "skipped",
                    "unknown",
                )
            )
            or task["mode"] == "Manual"
            and (
                "finished" not in task
                and any(k in task for k in ("exit_code", "cancelled", "uncertain"))
                or task.get("uncertain", False)
                or task.get("cancelled", False)
                or "outcome" in task
                and task["outcome"] not in ("succeeded", "warning", "failed")
            )
            or "exit_code" in task
            and (
                type(task["exit_code"]) is not int or not 0 <= task["exit_code"] <= 255
            )
        ):
            raise IncompatibleRegistry("Unsupported task coordination record")
    return state


def save(directory, state):
    fd, path = tempfile.mkstemp(prefix=".tasks-", dir=f"/proc/self/fd/{directory}")
    name = os.path.basename(path)
    try:
        with os.fdopen(fd, "w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(
                dict(type="few-chat2agent.task-registry", version=1, tasks=state),
                stream,
            )
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, "tasks.json", src_dir_fd=directory, dst_dir_fd=directory)
        sync_fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY, dir_fd=directory)
        try:
            os.fsync(sync_fd)
        finally:
            os.close(sync_fd)
    finally:
        try:
            os.unlink(name, dir_fd=directory)
        except FileNotFoundError:
            pass


@contextmanager
def notification_turn(directory):
    """Link successive deliveries under the registry lock without waiting there."""
    with ExitStack() as held:
        try:
            previous = checked_open(directory, "delivery", os.O_RDONLY)
        except FileNotFoundError:
            previous = None
        else:
            held.callback(os.close, previous)
        current, path = tempfile.mkstemp(
            prefix=".delivery-", dir=f"/proc/self/fd/{directory}"
        )
        held.callback(os.close, current)
        name = os.path.basename(path)
        try:
            os.fchmod(current, 0o600)
            fcntl.flock(current, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.replace(name, "delivery", src_dir_fd=directory, dst_dir_fd=directory)
        except BaseException:
            os.unlink(name, dir_fd=directory)
            raise
        # The next writer pins this inode before replacing the directory entry.
        yield previous
