"""Validate the task DAG and frozen resource and settings snapshots."""

import re
from graphlib import TopologicalSorter
from pathlib import Path

from few_chat2agent.config import handoff_config
from few_chat2agent.coordination import resources as resource_policy
from few_chat2agent.persistence.json_records import read_json, read_text

BATCH_FORMAT_VERSION = 2
MAX_STATE = 16 * 1024 * 1024


class IncompatibleBatchVersion(ValueError):
    """The persisted batch or input manifest uses an unsupported version."""


def require_version(manifest, source):
    if (
        not isinstance(manifest, dict)
        or manifest.get("type") != "few-chat2agent.batch-manifest"
    ):
        raise ValueError(
            f"Unsupported batch {source} type; expected few-chat2agent.batch-manifest"
        )
    version = manifest.get("version")
    if type(version) is not int or version != BATCH_FORMAT_VERSION:
        raise IncompatibleBatchVersion(
            f"Unsupported batch {source} version {version!r}; "
            f"only version {BATCH_FORMAT_VERSION} is supported"
        )


def parse_manifest(raw, base):
    return normalize_manifest(read_json(raw), base)


def normalize_manifest(manifest, base, snapshot=False):
    require_version(manifest, "manifest")
    if manifest.keys() - {"type", "version", "tasks", "max_parallel"}:
        raise ValueError("Invalid batch manifest keys")
    parallel = manifest.get("max_parallel", 1)
    if type(parallel) is not int or parallel < 1:
        raise ValueError("max_parallel must be a positive integer")
    tasks = manifest.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("Manifest tasks must be a nonempty array")
    normalized = []
    graph = {}
    prompt_bytes = 0
    for task in tasks:
        if (
            not isinstance(task, dict)
            or not {"id", "project"} <= task.keys()
            or task.keys()
            - {
                "id",
                "project",
                "prompt",
                "prompt_file",
                "depends_on",
                "repositories_ro",
                "repositories_rw",
                "write_scopes",
            }
        ):
            raise ValueError("Invalid batch task keys")
        name = task["id"]
        if not isinstance(name, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name
        ):
            raise ValueError("Invalid task id")
        if name in graph:
            raise ValueError(f"Duplicate task id: {name}")
        project = task["project"]
        if not isinstance(project, str) or not project or "\0" in project:
            raise ValueError("Manifest project must be a directory path")
        if snapshot:
            path = Path(project)
            if not path.is_absolute() or str(path) != project or ".." in path.parts:
                raise ValueError("Invalid snapshot project")
        else:
            project = str(resource_policy.canonical_project(Path(base) / project))
        deps = task.get("depends_on", [])
        if (
            not isinstance(deps, list)
            or any(not isinstance(dep, str) for dep in deps)
            or len(set(deps)) != len(deps)
        ):
            raise ValueError("depends_on must be a list of unique task IDs")
        prompt = task_prompt(task, base, snapshot)
        prompt_bytes += len(prompt.encode("utf-8"))
        if prompt_bytes > MAX_STATE:
            raise ValueError("Batch prompts exceed size limit")
        repositories = resource_policy.repository_selection(
            task.get("repositories_ro", []), task.get("repositories_rw", [])
        )
        normalized.append(
            dict(
                id=name,
                project=project,
                prompt=prompt,
                depends_on=deps,
                repositories_ro=[
                    name for name, mode in repositories.items() if mode == "ro"
                ],
                repositories_rw=[
                    name for name, mode in repositories.items() if mode == "rw"
                ],
            )
        )
        if "write_scopes" in task:
            normalized[-1]["write_scopes"] = resource_policy.normalize_scopes(
                task["write_scopes"]
            )
        graph[name] = deps
    for name, deps in graph.items():
        if not graph.keys() >= set(deps):
            raise ValueError(f"Unknown dependency for task {name}")
    # prepare validates cycles without traversing Python's call stack.
    TopologicalSorter(graph).prepare()
    return dict(
        type="few-chat2agent.batch-manifest",
        version=BATCH_FORMAT_VERSION,
        max_parallel=parallel,
        tasks=normalized,
    )


def task_prompt(task, base, snapshot):
    if "prompt_file" in task and not snapshot and "prompt" not in task:
        filename = task["prompt_file"]
        if not isinstance(filename, str) or not filename or "\0" in filename:
            raise ValueError(f"Invalid prompt file for task: {task['id']}")
        prompt = read_text(Path(base) / filename, limit=1024 * 1024)
    elif "prompt" in task and "prompt_file" not in task:
        prompt = task["prompt"]
    else:
        raise ValueError("Each task must contain exactly one supported prompt source")
    if not isinstance(prompt, str) or not prompt.strip() or "\0" in prompt:
        raise ValueError(f"Invalid prompt for task: {task['id']}")
    return prompt


def union_resources(groups):
    roots = {}
    resources = {}
    for group in groups.values():
        for path, record in group["roots"].items():
            if path in roots and record["identity"] != roots[path]["identity"]:
                raise ValueError(f"Resource identity changed: {path}")
            roots[path] = record
        for path, record in resource_policy.execution_resources(group["roots"]).items():
            if path in resources and not (
                resource_policy.identity_matches(
                    resources[path]["identity"], record["identity"]
                )
                or resource_policy.identity_matches(
                    record["identity"], resources[path]["identity"]
                )
            ):
                raise ValueError(f"Resource identity changed: {path}")
            if path not in resources or record["mode"] == "rw":
                resources[path] = record
    resource_policy.validate_roots(roots)
    return {
        path: record
        for path, record in resources.items()
        if not any(
            str(parent) in resources
            and (record["mode"] == "ro" or resources[str(parent)]["mode"] == "rw")
            for parent in Path(path).parents
        )
    }


def validate_state(directory, state):
    if (
        not isinstance(state, dict)
        or state.get("type") != "few-chat2agent.batch-state"
    ):
        raise ValueError("Unsupported batch state type; expected few-chat2agent.batch-state")
    version = state.get("version")
    if type(version) is not int or version != BATCH_FORMAT_VERSION:
        raise IncompatibleBatchVersion(
            f"Unsupported batch state version {version!r}; "
            f"only version {BATCH_FORMAT_VERSION} is supported"
        )
    require_version(state.get("manifest"), "state")
    if (
        set(state)
        != {
            "type",
            "version",
            "batch_id",
            "manifest",
            "resources",
            "settings",
            "recovery",
        }
        or state["batch_id"] != directory.name
        or normalize_manifest(state["manifest"], directory, snapshot=True)
        != state["manifest"]
    ):
        raise ValueError("Invalid batch snapshot")
    settings = handoff_config.validate(state["settings"])
    frozen = handoff_config.serialize(settings)
    # Additive presentation settings may be absent from older snapshots.
    # Do not rewrite their on-disk evidence or accept missing other fields.
    expected = handoff_config.serialize(settings)
    for field in ("bell", "broadcast"):
        if field not in state["settings"].get("notifications", {}):
            del expected["notifications"][field]
    if expected != state["settings"]:
        raise ValueError("Incomplete frozen settings")
    state = dict(state, settings=frozen)
    recovery = state["recovery"]
    if (
        not isinstance(recovery, dict)
        or recovery.keys()
        != {"type", "version", "capture_metadata", "host_cap", "model_explicit"}
        or recovery.get("type") != "few-chat2agent.batch-recovery-settings"
        or type(recovery["version"]) is not int
        or recovery["version"] != 1
        or type(recovery["capture_metadata"]) is not bool
        or type(recovery["host_cap"]) is not int
        or recovery["host_cap"] != settings.orchestration.host_max_parallel
        or recovery["capture_metadata"] != settings.notifications.capture_metadata
        or not isinstance(recovery["model_explicit"], list)
        or any(
            not isinstance(key, str) or key not in dict(settings.codex.options())
            for key in recovery["model_explicit"]
        )
        or recovery["model_explicit"] != sorted(set(recovery["model_explicit"]))
        or any(
            key not in recovery["model_explicit"]
            and value != handoff_config.CODEX_DEFAULTS.get(key)
            for key, value in settings.codex.options()
        )
    ):
        raise ValueError("Invalid batch recovery snapshot")
    resources = state["resources"]
    tasks = state["manifest"]["tasks"]
    if not isinstance(resources, dict) or resources.keys() != {
        task["id"] for task in tasks
    }:
        raise ValueError("Invalid resource snapshot")
    for task in tasks:
        project = task["project"]
        snapshot = resources[task["id"]]
        if not resource_policy.valid_snapshot_header(snapshot):
            raise ValueError("Invalid task resource snapshot")
        group = snapshot["roots"]
        if not isinstance(group, dict) or project not in group:
            raise ValueError("Missing primary project resource")
        bindings = snapshot["bindings"]
        repositories = resource_policy.repository_selection(
            task["repositories_ro"], task["repositories_rw"]
        )
        if (
            not isinstance(bindings, dict)
            or bindings.keys() != repositories.keys()
            or any(not isinstance(path, str) for path in bindings.values())
            or len(group) != len(bindings) + 1
            or group.keys() != {project, *bindings.values()}
        ):
            raise ValueError("Invalid repository bindings")
        for name, record in group.items():
            path = Path(name)
            scopes = task.get("write_scopes", ["/"]) if name == project else ["/"]
            fields = (
                {"mode", "identity"}
                if scopes == ["/"]
                else {"mode", "identity", "scopes"}
            )
            if (
                not path.is_absolute()
                or str(path) != name
                or ".." in path.parts
                or "\0" in name
                or not isinstance(record, dict)
                or record.keys() != fields
                or record["mode"] not in ("rw", "ro")
                or (name == project and record["mode"] != "rw")
                or not resource_policy.valid_identity(record["identity"])
                or len(record["identity"]) != len(path.parts)
                or any(number < 0 for pair in record["identity"] for number in pair)
            ):
                raise ValueError("Invalid resource snapshot entry")
            if scopes != ["/"]:
                scope_records = record["scopes"]
                if not isinstance(scope_records, dict) or scope_records.keys() != set(
                    scopes
                ):
                    raise ValueError("Invalid write scope snapshot")
                for scope, identity in scope_records.items():
                    depth = len(Path(scope).parts) - 1
                    if (
                        not resource_policy.valid_identity(identity)
                        or len(identity) != len(record["identity"]) + depth
                        or identity[depth:] != record["identity"]
                        or any(
                            pair != resource_policy.MISSING_DIRECTORY
                            and resource_policy.MISSING_DIRECTORY
                            in identity[index + 1 :]
                            for index, pair in enumerate(identity[:depth])
                        )
                    ):
                        raise ValueError("Invalid write scope identity")
        if any(
            group[path]["mode"] != repositories[name] for name, path in bindings.items()
        ):
            raise ValueError("Repository bindings do not match declared modes")
    union_resources(resources)
    return state
