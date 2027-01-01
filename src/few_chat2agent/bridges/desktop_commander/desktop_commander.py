"""Maintain the local Desktop Commander installation and support service diagnostics."""

import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.file_operations import atomic_write, locked_directory
from few_chat2agent.shared.json_records import read_text

PACKAGE = "@wonderwhy-er/desktop-commander"
NPM_TIMEOUT = 300
READINESS_TIMEOUT = 45
STABLE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:\+[A-Za-z0-9.-]+)?")


def state_directory(*, write=False):
    return runtime_context.coordination_path("desktop-commander", write=write)


def installation_directory():
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / (
        "few-chat2agent/desktop-commander"
    )


def record_failure(component, message):
    state = state_directory(write=True)
    entry = f"{datetime.now(UTC).isoformat()} {message}\n"
    with locked_directory(state) as directory:
        atomic_write(state / f"{component}-failure", entry.encode(), directory)


def show_failures(stream, *, active_since=None):
    state = state_directory()
    found = False
    for component in ("maintenance", "service"):
        try:
            entry = read_text(
                state / f"{component}-failure", limit=65536, private=True
            ).strip()
        except FileNotFoundError:
            continue
        stamp, _, message = entry.partition(" ")
        try:
            failure = datetime.fromisoformat(stamp)
            if failure.tzinfo is None:
                raise ValueError("Missing timezone")
        except ValueError:
            failure = None
        if (
            component == "service"
            and active_since is not None
            and failure is not None
            and active_since > failure
        ):
            continue
        if failure is not None:
            stamp = failure.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
            message = message.removesuffix(". See the user service journal.")
            entry = f"{stamp} ({message})"
        print(f"   ⚠️ Last {component} failure: {entry}", file=stream)
        found = True
    return found


def installed_command(prefix):
    package = prefix / "node_modules" / PACKAGE
    metadata = json.loads((package / "package.json").read_text())
    version = metadata.get("version") if isinstance(metadata, dict) else None
    if (
        not isinstance(version, str)
        or not STABLE.fullmatch(version)
        or metadata.get("name") != PACKAGE
    ):
        raise ValueError(
            "Installed Desktop Commander package does not match a stable release"
        )
    bins = metadata.get("bin")
    basename = PACKAGE.rsplit("/", 1)[-1]
    if isinstance(bins, str):
        name = basename
    elif isinstance(bins, dict) and bins:
        # Match npm exec's selection for a package specified without a binary name.
        name = next(iter(bins)) if len(set(bins.values())) == 1 else basename
        if name not in bins:
            raise ValueError("Could not select the Desktop Commander executable")
    else:
        raise ValueError("Desktop Commander package has no executable")
    if not isinstance(name, str) or not re.fullmatch(
        r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", name
    ):
        raise ValueError("Invalid Desktop Commander executable name")
    executable = prefix / "node_modules/.bin" / name
    target = bins if isinstance(bins, str) else bins[name]
    if not isinstance(target, str):
        raise ValueError("Invalid Desktop Commander executable target")
    target = package / target
    resolved = executable.resolve()
    if (
        package.resolve() not in resolved.parents
        or resolved != target.resolve()
        or not executable.is_file()
        or not os.access(executable, os.X_OK)
    ):
        raise ValueError("Desktop Commander executable is missing or invalid")
    return [str(executable), "remote"]


def local_prefix():
    return installation_directory() / "local"


def launch_command(prefix):
    try:
        return installed_command(prefix)
    except FileNotFoundError as error:
        raise ValueError(
            "No Desktop Commander installation. Start the managed service or run "
            f"{shlex.join(public_command('bridge', '--update'))} before launching."
        ) from error


def bounded(command, timeout, *, env=None, cwd=None):
    def terminate(number, _frame):
        raise SystemExit(128 + number)

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        with subprocess.Popen(
            command, stdin=subprocess.DEVNULL, start_new_session=True, env=env, cwd=cwd
        ) as process:
            try:
                process.wait(timeout=timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt, SystemExit):
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                raise
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, command)
    finally:
        signal.signal(signal.SIGTERM, previous)


def maintenance_failure(error):
    print(f"Desktop Commander update failed: {error}", file=sys.stderr)
    try:
        record_failure("maintenance", str(error))
    except (OSError, ValueError) as state_error:
        print(
            f"Could not persist Desktop Commander maintenance failure: {state_error}",
            file=sys.stderr,
        )


def update():
    from few_chat2agent.worker.engines import handoff_config

    handoff_config.load()
    runtime_context.coordination_path("data", write=True)
    prefix = local_prefix()
    prefix.mkdir(parents=True, mode=0o700, exist_ok=True)
    env = dict(os.environ, CI="true")
    npm = [
        "npm",
        "--yes",
        "--no-audit",
        "--no-fund",
        "--prefer-online",
        "install",
        "--global=false",
        "--prefix",
        str(prefix),
        "--no-save",
        "--package-lock=false",
        f"{PACKAGE}@latest",
    ]
    with locked_directory(prefix, nonblocking=True):
        try:
            bounded(npm, NPM_TIMEOUT, env=env, cwd=prefix)
            installed_command(prefix)
        except (
            OSError,
            ValueError,
            TypeError,
            RuntimeError,
            subprocess.SubprocessError,
        ) as error:
            maintenance_failure(error)
            try:
                installed_command(prefix)
            except (OSError, ValueError, TypeError, RuntimeError) as fallback_error:
                raise ValueError(
                    f"No valid local Desktop Commander installation: {fallback_error}"
                ) from error
            print(
                "Using the validated local Desktop Commander installation.",
                file=sys.stderr,
            )
            return
        (state_directory() / "maintenance-failure").unlink(missing_ok=True)
        print("Desktop Commander local installation is ready.")


def readiness():
    from few_chat2agent.shared.config import bridges
    from few_chat2agent.worker.engines import handoff_config

    settings = handoff_config.load()
    if settings.bridge != bridges.DESKTOP:
        raise ValueError("Bridge selection changed during readiness check")
    probe = settings.desktop_commander.readiness_probe
    if not probe:
        return
    if not Path(probe).is_absolute():
        raise ValueError(
            "Desktop Commander readiness probe must be an absolute executable path"
        )
    deadline = time.monotonic() + READINESS_TIMEOUT
    while time.monotonic() < deadline:
        try:
            bounded([probe], min(5, max(0.01, deadline - time.monotonic())))
            return
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            time.sleep(1)
    raise ValueError(
        f"Desktop Commander readiness probe did not succeed within {READINESS_TIMEOUT} seconds"
    )


def main(mode):
    try:
        if mode == "--update":
            update()
        elif mode == "--readiness":
            readiness()
        elif mode == "--service-result":
            result = os.environ.get("SERVICE_RESULT")
            if result and result != "success":
                code = os.environ.get("EXIT_CODE", "unknown")
                status = os.environ.get("EXIT_STATUS", "unknown")
                record_failure(
                    "service",
                    f"{result} ({code} {status}). See the user service journal.",
                )
        else:
            return 2
    except BlockingIOError:
        print(
            "Desktop Commander installation is in use by another bridge or update.",
            file=sys.stderr,
        )
        return 1
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as error:
        print(f"Desktop Commander: {error}", file=sys.stderr)
        return 1
    return 0
