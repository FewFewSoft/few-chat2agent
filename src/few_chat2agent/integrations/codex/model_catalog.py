"""Informational catalog snapshots from the native Codex cache."""

import argparse
import fcntl
import json
import os
import re
import stat
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from few_chat2agent.config import handoff_config
from few_chat2agent.system import runtime_context

LIMIT = 4 * 1024 * 1024
HISTORY_LIMIT = 30
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Missing catalog timestamp")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Catalog timestamp has no timezone")
    return result


def read_json(path, *, private=False):
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("Expected a regular catalog file")
        if private and (
            before.st_uid != os.getuid() or stat.S_IMODE(before.st_mode) != 0o600
        ):
            raise ValueError("Unsafe local catalog file")
        raw = stream.read(LIMIT + 1)
        after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ):
            raise ValueError("Catalog changed during read")
    if len(raw) > LIMIT:
        raise ValueError("Catalog exceeds size limit")
    return json.loads(raw, object_pairs_hook=handoff_config.unique)


def normalize(raw, now):
    if not isinstance(raw, dict):
        raise ValueError("Invalid native catalog")
    fetched = timestamp(raw.get("fetched_at"))
    version = raw.get("client_version")
    entries = raw.get("models")
    if (
        fetched > now
        or not isinstance(version, str)
        or not IDENTIFIER.fullmatch(version)
        or not isinstance(entries, list)
        or not entries
    ):
        raise ValueError("Incomplete native catalog")
    visible = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("visibility") not in (
            "list",
            "hide",
            "api_only",
        ):
            raise ValueError("Unknown or missing catalog visibility")
        if entry["visibility"] != "list":
            continue
        slug = entry.get("slug")
        levels = entry.get("supported_reasoning_levels")
        default = entry.get("default_reasoning_level")
        if (
            not isinstance(slug, str)
            or not IDENTIFIER.fullmatch(slug)
            or slug in visible
            or not isinstance(levels, list)
            or "default_reasoning_level" not in entry
            or not all(
                isinstance(level, dict)
                and isinstance(level.get("effort"), str)
                and IDENTIFIER.fullmatch(level["effort"])
                for level in levels
            )
            or (
                default is not None
                and (
                    not isinstance(default, str)
                    or default not in {level["effort"] for level in levels}
                )
            )
        ):
            raise ValueError("Incomplete visible model")
        visible[slug] = dict(
            efforts=sorted({level["effort"] for level in levels}),
            default_effort=default,
        )
        # Only documented, typed capabilities are compared. Priority cannot establish a default.
        for key in (
            "supports_reasoning_summaries",
            "support_verbosity",
            "supports_parallel_tool_calls",
            "supports_image_detail_original",
            "supported_in_api",
            "context_window",
            "max_context_window",
        ):
            if key in entry:
                value = entry[key]
                if value is not None and type(value) is not (
                    int if key.endswith("context_window") else bool
                ):
                    raise ValueError("Invalid visible capability")
                visible[slug][key] = value
        for key in (
            "shell_type",
            "apply_patch_tool_type",
            "web_search_tool_type",
            "reasoning_summary_format",
            "default_reasoning_summary",
            "default_verbosity",
        ):
            if key in entry:
                value = entry[key]
                if value is not None and (
                    not isinstance(value, str) or not IDENTIFIER.fullmatch(value)
                ):
                    raise ValueError("Invalid visible capability")
                visible[slug][key] = value
        if "input_modalities" in entry:
            modalities = entry["input_modalities"]
            if not isinstance(modalities, list) or not all(
                isinstance(item, str) and IDENTIFIER.fullmatch(item)
                for item in modalities
            ):
                raise ValueError("Invalid visible input modalities")
            visible[slug]["input_modalities"] = sorted(set(modalities))
    return dict(
        fetched_at=fetched.isoformat(),
        client_version=version,
        models=visible,
        source="Codex models_cache.json",
        upstream_default=None,
    )


def difference(previous, current):
    if previous is None:
        return None
    old, new = previous["models"], current["models"]
    return dict(
        added=sorted(new.keys() - old.keys()),
        removed=sorted(old.keys() - new.keys()),
        changed={
            name: dict(before=old[name], after=new[name])
            for name in sorted(old.keys() & new.keys())
            if old[name] != new[name]
        },
    )


def load_state(path):
    try:
        state = read_json(path, private=True)
    except FileNotFoundError:
        return dict(
            type="few-chat2agent.model-cache",
            version=1,
            current=None,
            previous=None,
            history=[],
        )
    if (
        not isinstance(state, dict)
        or state.get("type") != "few-chat2agent.model-cache"
        or type(state.get("version")) is not int
        or state["version"] != 1
        or not isinstance(state.get("history"), list)
        or not isinstance(state.get("current"), dict)
    ):
        raise ValueError("Invalid watcher state")
    for snapshot in (state["current"], state.get("previous")):
        if snapshot is None:
            continue
        if (
            not isinstance(snapshot, dict)
            or snapshot.keys()
            != {"fetched_at", "client_version", "models", "source", "upstream_default"}
            or snapshot["source"] != "Codex models_cache.json"
            or snapshot["upstream_default"] is not None
            or not isinstance(snapshot["models"], dict)
            or not isinstance(snapshot["client_version"], str)
            or not IDENTIFIER.fullmatch(snapshot["client_version"])
        ):
            raise ValueError("Invalid saved catalog snapshot")
        timestamp(snapshot["fetched_at"])
        for name, info in snapshot["models"].items():
            if (
                not IDENTIFIER.fullmatch(name)
                or not isinstance(info, dict)
                or not isinstance(info.get("efforts"), list)
                or "default_effort" not in info
                or not all(
                    isinstance(level, str) and IDENTIFIER.fullmatch(level)
                    for level in info["efforts"]
                )
                or (
                    info["default_effort"] is not None
                    and info["default_effort"] not in info["efforts"]
                )
            ):
                raise ValueError("Invalid saved visible model")
    if (
        set(state) != {"type", "version", "current", "previous", "history"}
        or len(state["history"]) > HISTORY_LIMIT
        or (
            state["previous"]
            and timestamp(state["previous"]["fetched_at"])
            >= timestamp(state["current"]["fetched_at"])
        )
    ):
        raise ValueError("Invalid catalog history")
    return state


def refresh(source, directory, now, max_age):
    """Publish a single atomic record, retaining the previous valid observation."""
    current = normalize(read_json(source), now)
    if (now - timestamp(current["fetched_at"])).total_seconds() > max_age:
        raise ValueError("Native catalog cache is stale")
    directory.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("Unsafe watcher data directory")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = directory / "model-catalog.json"
        state = load_state(path)
        previous = state["current"]
        if previous and timestamp(current["fetched_at"]) <= timestamp(
            previous["fetched_at"]
        ):
            if current == previous:
                return state
            raise ValueError(
                "Native catalog is older than or conflicts with the last observation"
            )
        diff = difference(previous, current)
        history = state["history"] + [
            dict(
                observed_at=now.isoformat(), fetched_at=current["fetched_at"], diff=diff
            )
        ]
        state = dict(
            type="few-chat2agent.model-cache",
            version=1,
            current=current,
            previous=previous,
            history=history[-HISTORY_LIMIT:],
        )
        data = json.dumps(state, sort_keys=True, indent=2).encode()
        if len(data) > LIMIT:
            raise ValueError("Watcher state exceeds size limit")
        tmp_fd, name = tempfile.mkstemp(dir=directory, prefix=".model-catalog-")
        try:
            with os.fdopen(tmp_fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, path)
            os.fsync(fd)
        finally:
            Path(name).unlink(missing_ok=True)
        return state
    finally:
        os.close(fd)


def display(state, settings, now, stream):
    for line in handoff_config.model_lines(settings):
        print(line, file=stream)
    current = state["current"]
    if current is None:
        print("Model catalog: Unavailable; upstream default: Unknown", file=stream)
        return
    age = (now - timestamp(current["fetched_at"])).total_seconds()
    stale = age > settings.model_catalog.cache_hours * 3600 or age < 0
    model = dict(settings.codex.options()).get("model")
    if model and model not in current["models"]:
        print(
            f"WARNING: configured model {model} is absent from the last visible catalog.",
            file=stream,
        )
    print(
        f"Model catalog: {current['source']}, Codex {current['client_version']}, "
        f"{current['fetched_at']} ({'stale' if stale else 'fresh'})",
        file=stream,
    )
    print(
        "Upstream default model: Unknown (native cache has no verified default flag)",
        file=stream,
    )
    for name, info in sorted(current["models"].items()):
        print(
            f"  {name}: {', '.join(info['efforts'])}; default effort: {info['default_effort'] or 'Unknown'}",
            file=stream,
        )
    diff = difference(state["previous"], current)
    if diff is not None:
        print("Catalog additions: " + (", ".join(diff["added"]) or "none"), file=stream)
        print(
            "Catalog removals: " + (", ".join(diff["removed"]) or "none"), file=stream
        )
        for name, change in diff["changed"].items():
            print(
                f"Catalog change {name}: {json.dumps(change, sort_keys=True)}",
                file=stream,
            )


EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max", "ultra")


def display_banner(state, settings, now, stream, *, color=False):
    """Compact terminal view; the status/refresh reports retain full provenance."""
    options = dict(settings.codex.options())
    model = options.get("model")
    effort = options.get("model_reasoning_effort")
    current = state["current"]
    models = current["models"] if current else {}
    selected = models.get(model) if model else None

    def styled(value, *codes):
        return f"\033[{';'.join(codes)}m{value}\033[0m" if color and codes else value

    if current is None:
        print("⚠️ Model catalog: Unavailable", file=stream)
    else:
        age = (now - timestamp(current["fetched_at"])).total_seconds()
        stale = not 0 <= age <= settings.model_catalog.cache_hours * 3600
        freshness = " (stale)" if stale else ""
        print(
            f"📚 Model catalog · Codex {current['client_version']}{freshness}",
            file=stream,
        )
        diff = difference(state["previous"], current) or {}
        added = set(diff.get("added", []))
        removed = set(diff.get("removed", []))
        names = sorted(models.keys() | removed)
        width = max(map(len, names), default=0)
        levels = {level for info in models.values() for level in info["efforts"]}
        ordered = [level for level in EFFORT_ORDER if level in levels]
        ordered.extend(sorted(levels.difference(EFFORT_ORDER)))
        for name in names:
            if name in removed:
                print(f"  {styled('- ' + name, '31')}", file=stream)
                continue
            info = models[name]
            mark = styled("+", "32") if name in added else " "
            label = (
                styled(" " + name + " ", "30", "46")
                if name == model
                else " " + name + " "
            )
            label += " " * (width - len(name))
            cells = []
            for level in ordered:
                if level not in info["efforts"]:
                    cells.append(" " * (len(level) + 2))
                    continue
                codes = []
                if level == info["default_effort"]:
                    codes.append("1")
                if name == model and level == effort:
                    codes.extend(("30", "46"))
                cells.append(styled(" " + level + " ", *codes))
            suffix = (
                "" if color else f"  (default: {info['default_effort'] or 'Unknown'})"
            )
            print(f"  {mark}{label} {''.join(cells).rstrip()}{suffix}", file=stream)
        if diff.get("changed"):
            print(
                "⚠️ Catalog capabilities changed: " + ", ".join(sorted(diff["changed"])),
                file=stream,
            )
        if model and selected is None:
            print(
                f"⚠️ Configured model {model} is absent from the last visible catalog.",
                file=stream,
            )
        if selected is not None and effort and effort not in selected["efforts"]:
            print(
                f"⚠️ Configured reasoning effort {effort} is absent for {model}.",
                file=stream,
            )

    if not color or selected is None:
        print(f"🤖 Model: {model or 'Unknown'}", file=stream)
    if not color or selected is None or effort not in selected["efforts"]:
        print(f"🧠 Reasoning effort: {effort or 'Unknown'}", file=stream)
    if model is None or effort is None:
        print("⚠️ OpenAI defaults may change and affect quotas.", file=stream)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="few-chat2agent models", description=__doc__)
    parser.add_argument(
        "action",
        choices=("status", "refresh", "banner"),
        help="refresh imports the native local cache; it does not contact OpenAI",
    )
    parser.add_argument("--compact", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--color", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    compact = args.compact or args.action == "banner"

    def render(state, settings, now):
        if compact:
            display_banner(state, settings, now, sys.stdout, color=args.color)
        else:
            display(state, settings, now, sys.stdout)

    try:
        settings = handoff_config.load()
        private = runtime_context.bind()
        directory = runtime_context.coordination_path("data")
        now = datetime.now(UTC)
        try:
            state = load_state(directory / "model-catalog.json")
        except (OSError, ValueError, RecursionError, KeyError, TypeError) as error:
            render(dict(current=None), settings, now)
            print(f"Model catalog snapshot unavailable: {error}", file=sys.stderr)
            return 1
        code = 0
        age = (
            (now - timestamp(state["current"]["fetched_at"])).total_seconds()
            if state["current"] is not None
            else None
        )
        if args.action == "refresh" or (
            args.action == "banner"
            and (
                age is None or not 0 <= age <= settings.model_catalog.cache_hours * 3600
            )
        ):
            try:
                home = (
                    private.root / "codex"
                    if private
                    else Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
                )
                directory = runtime_context.coordination_path("data", write=True)
                state = refresh(
                    home / "models_cache.json",
                    directory,
                    now,
                    settings.model_catalog.cache_hours * 3600,
                )
            except (OSError, ValueError, RecursionError) as error:
                print(f"Model catalog refresh unavailable: {error}", file=sys.stderr)
                code = 1
        render(state, settings, now)
        return code
    except (OSError, ValueError, RecursionError, KeyError, TypeError) as error:
        print(f"Model catalog unavailable: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
