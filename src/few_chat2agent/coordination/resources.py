"""Canonical resource identities, scope normalization and overlap validation."""

import hashlib
import os
import re
import stat
import unicodedata
from pathlib import Path

from few_chat2agent.persistence.lock_records import lock_root
from few_chat2agent.system import runtime_context

MISSING_DIRECTORY = [-1, -1]


def canonical_project(path):
    try:
        project = Path(path).resolve(strict=True)
    except RuntimeError as error:
        raise ValueError(f"Invalid project symlink: {path}") from error
    if not project.is_dir():
        raise ValueError("Project directory must exist")
    runtime = runtime_context.bind()
    return runtime.project(project) if runtime is not None else project


def key(project):
    root = lock_root().parent.resolve() / lock_root().name
    if project == root or project in root.parents or root in project.parents:
        raise ValueError("Project overlaps the private lock directory")
    return hashlib.sha256(os.fsencode(project)).hexdigest()


def root_identity(project):
    """Identify the directory and its ancestry, including alternate mount aliases."""
    chain = []
    for path in (project, *project.parents):
        info = path.stat()
        chain.append([info.st_dev, info.st_ino])
    return chain


def check_mount_layout(project, *, scoped=False):
    # A bind mount of a subtree can hide its ancestry from path and inode checks.
    filesystems = {}
    with open("/proc/self/mountinfo", "rb") as stream:
        for line in stream:
            fields = line.split()
            root, target = fields[3:5]
            mount = Path(
                os.fsdecode(
                    re.sub(
                        rb"\\([0-7]{3})",
                        lambda match: bytes((int(match[1], 8),)),
                        target,
                    )
                )
            )
            if project in mount.parents or (
                root != b"/" and (mount == project or mount in project.parents)
            ):
                raise ValueError(f"Unsupported mount layout for resource: {project}")
            if scoped and (mount == project or mount in project.parents):
                filesystems.setdefault(mount, []).append(fields[fields.index(b"-") + 1])
    if scoped:
        nearest = max(filesystems, key=lambda mount: len(mount.parts), default=None)
        types = filesystems.get(nearest, [])
        if len(types) != 1 or types[0] not in (
            b"ext2",
            b"ext3",
            b"ext4",
            b"xfs",
            b"btrfs",
            b"tmpfs",
            b"overlay",
        ):
            raise ValueError(f"Unsupported filesystem for directory scopes: {project}")


def checked_root(path, *, home=None):
    project = canonical_project(path)
    if home is not None and home not in project.parents:
        raise ValueError(f"Repository must resolve strictly under HOME: {path.name}")
    key(project)
    check_mount_layout(project)
    # Git indirection may share writable metadata outside this reservation.
    for directory in (project, *project.parents):
        marker = directory / ".git"
        if (
            marker.is_symlink()
            or marker.exists()
            and (
                directory != project
                or not marker.is_dir()
                or os.path.lexists(marker / "commondir")
            )
        ):
            raise ValueError(f"Unsupported Git metadata layout: {marker}")
    if any(
        os.environ.get(name)
        for name in (
            "GIT_DIR",
            "GIT_COMMON_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_OBJECT_DIRECTORY",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        )
    ):
        raise ValueError(
            "Git environment redirects resources outside project coordination"
        )
    return project


def repository_selection(readonly, writable):
    selection = {}
    for field, mode, names in (
        ("repositories_ro", "ro", readonly),
        ("repositories_rw", "rw", writable),
    ):
        if not isinstance(names, list):
            raise ValueError(f"{field} must be an array of repository basenames")
        for name in names:
            if (
                not isinstance(name, str)
                or name in ("", ".", "..")
                or "/" in name
                or any(ord(char) < 32 or ord(char) == 127 for char in name)
            ):
                raise ValueError(f"{field} must contain repository basenames")
            if name in selection:
                raise ValueError(f"Duplicate or conflicting repository name: {name}")
            selection[name] = mode
    return dict(sorted(selection.items()))


def normalize_scopes(scopes):
    if not isinstance(scopes, list) or not scopes:
        raise ValueError(
            "write_scopes must be a nonempty array of rooted directory paths"
        )
    paths = set()
    for scope in scopes:
        if (
            not isinstance(scope, str)
            or not scope.startswith("/")
            or any(ord(char) < 32 or ord(char) == 127 for char in scope)
        ):
            raise ValueError("Invalid write scope")
        parts = scope.split("/")[1:]
        if any(part in (".", "..") or part.casefold() == ".git" for part in parts):
            raise ValueError(f"Unsupported write scope: {scope}")
        paths.add(Path("/" + "/".join(filter(None, parts))))
    return sorted(
        str(path)
        for path in paths
        if not any(parent in paths for parent in path.parents)
    )


def scope_identity(project, path):
    """Walk without following links and retain the identity of every existing ancestor."""
    relative = path.relative_to(project)
    identity = root_identity(project)
    fd = os.open(project, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if [info.st_dev, info.st_ino] != identity[0]:
            raise ValueError(f"Scope project changed: {project}")
        missing = False
        for part in relative.parts:
            if not missing:
                try:
                    child = os.open(
                        part, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
                    )
                except FileNotFoundError:
                    missing = True
                else:
                    os.close(fd)
                    fd = child
                    info = os.fstat(fd)
                    identity.insert(0, [info.st_dev, info.st_ino])
                    continue
            identity.insert(0, MISSING_DIRECTORY)
        for component, expected in zip((path, *path.parents), identity):
            try:
                info = component.lstat()
            except FileNotFoundError:
                if expected == MISSING_DIRECTORY:
                    continue
                raise
            if not stat.S_ISDIR(info.st_mode) or [info.st_dev, info.st_ino] != expected:
                raise ValueError(f"Scope directory changed: {component}")
        check_mount_layout(path, scoped=True)
        # Recheck the project layout after the descriptor-relative walk.
        if checked_root(project) != project or identity[
            -len(project.parts) :
        ] != root_identity(project):
            raise ValueError(f"Scope project changed: {project}")
        return identity
    finally:
        os.close(fd)


def identity_matches(saved, current):
    return len(saved) == len(current) and all(
        old == new or old == MISSING_DIRECTORY for old, new in zip(saved, current)
    )


def scopes_for(project, snapshot):
    return list(snapshot["roots"][str(project)].get("scopes", {"/": None}))


def execution_resources(roots):
    resources = {}
    for project, record in roots.items():
        scopes = record.get("scopes")
        if scopes is None:
            resources[project] = record
            continue
        for scope, identity in scopes.items():
            resources[str(Path(project) / scope[1:])] = dict(
                mode="rw", identity=identity, project=project
            )
    return resources


def verify_resource(path, info):
    project = Path(info.get("project", path))
    if checked_root(project) != project:
        raise ValueError(f"Resource changed: {project}")
    if "project" in info:
        current = scope_identity(project, path)
        matches = identity_matches(info["identity"], current)
    else:
        current = root_identity(path)
        matches = current == info["identity"]
    if not matches:
        raise ValueError(f"Resource changed: {path}")
    return current


def valid_snapshot_header(snapshot):
    return (
        isinstance(snapshot, dict)
        and snapshot.keys() == {"type", "version", "roots", "bindings"}
        and snapshot["type"] == "few-chat2agent.resource-snapshot"
        and type(snapshot["version"]) is int
        and snapshot["version"] == 1
    )


def verify_snapshot(saved, current):
    if (
        not valid_snapshot_header(saved)
        or not valid_snapshot_header(current)
        or saved["bindings"] != current["bindings"]
        or saved["roots"].keys() != current["roots"].keys()
    ):
        return False
    for name, old in saved["roots"].items():
        new = current["roots"][name]
        if old["identity"] != new["identity"] or old["mode"] != new["mode"]:
            return False
        before, after = old.get("scopes", {}), new.get("scopes", {})
        if before.keys() != after.keys() or any(
            not identity_matches(identity, after[scope])
            for scope, identity in before.items()
        ):
            return False
    return True


def task_snapshot(project, repositories=None, *, write_scopes=None):
    """Resolve selected bindings and capture requested modes and root identities."""
    project = checked_root(project)
    modes = {project: "rw"}
    bindings = {}
    if repositories:
        home = canonical_project(Path.home())
        for name, mode in repositories.items():
            try:
                root = checked_root(home / name, home=home)
            except FileNotFoundError as error:
                raise ValueError(f"Missing repository under HOME: {name}") from error
            if root in modes:
                raise ValueError(
                    f"Duplicate or conflicting repository root for {name}: {root}"
                )
            modes[root] = mode
            bindings[name] = str(root)

    resources = {
        str(root): {"mode": mode, "identity": root_identity(root)}
        for root, mode in sorted(modes.items())
    }
    validate_roots(resources)
    if write_scopes is not None:
        scopes = normalize_scopes(write_scopes)
        if scopes != ["/"]:
            resources[str(project)]["scopes"] = {
                scope: scope_identity(project, project / scope[1:]) for scope in scopes
            }
    return {
        "type": "few-chat2agent.resource-snapshot",
        "version": 1,
        "roots": resources,
        "bindings": bindings,
    }


def overlaps(first, first_identity, second, second_identity):
    return (
        first == second
        or first in second.parents
        or second in first.parents
        or anchored_overlap(first, first_identity, second, second_identity)
        or anchored_overlap(second, second_identity, first, first_identity)
    )


def anchored_overlap(first, first_identity, second, second_identity):
    depth = next(
        (
            index
            for index, pair in enumerate(first_identity)
            if pair != MISSING_DIRECTORY
        ),
        None,
    )
    if depth is None or first_identity[depth] not in second_identity:
        return False
    if depth == 0:
        return True
    suffix = path_components(first)[-depth:]
    second_depth = second_identity.index(first_identity[depth])
    other_suffix = path_components(second)[-second_depth:] if second_depth else ()
    common = min(len(suffix), len(other_suffix))
    return suffix[:common] == other_suffix[:common]


def path_components(path):
    # Treat case and Unicode normalization aliases conservatively, including
    # paths that do not yet have an inode to compare.
    return tuple(unicodedata.normalize("NFKC", part).casefold() for part in path.parts)


def path_relationship(requested, reserved):
    first, second = path_components(requested), path_components(reserved)
    if first == second:
        return "same directory" if requested == reserved else "possible path alias"
    if first == second[: len(first)]:
        return "requested ancestor"
    if second == first[: len(second)]:
        return "requested descendant"
    return "identity alias"


def validate_roots(resources):
    previous = []
    for name, resource in resources.items():
        path = Path(name)
        identity = resource["identity"]
        if any(overlaps(path, identity, other, chain) for other, chain in previous):
            raise ValueError(f"Overlapping resource roots: {path}")
        previous.append((path, identity))


def valid_identity(identity):
    return (
        isinstance(identity, list)
        and bool(identity)
        and all(
            isinstance(pair, list)
            and len(pair) == 2
            and all(type(number) is int for number in pair)
            for pair in identity
        )
    )
