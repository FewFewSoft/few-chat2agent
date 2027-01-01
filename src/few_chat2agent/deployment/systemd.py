"""Managed systemd units and installation checks."""

import os
import stat
import subprocess
import sys
from pathlib import Path

from few_chat2agent.shared.bundle import public_command
from few_chat2agent.shared.config import bridges
from few_chat2agent.shared.runtime import RUNTIME_ROOT, instance_layout


class SetupError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def setup_color(message, color, *, stream=None):
    if stream is None:
        stream = sys.stdout
    return f"\033[{color}m{message}\033[0m" if stream.isatty() else message


def setup_success(message):
    print(setup_color(f"✓ {message}", "92"))


def unit_quote(value):
    escapes = {
        "\\": r"\\",
        '"': r"\"",
        "%": "%%",
        "\n": r"\n",
        "\r": r"\r",
        "\t": r"\t",
    }
    return "".join(escapes.get(char, char) for char in value)


BACKEND = "few-chat2agent.service"
BRIDGE = "desktop-commander.service"
SERVICES = (BACKEND, BRIDGE)
NULL_DESCRIPTION = "Null bridge (local only)"
MANAGED_BRIDGE = "FEW_CHAT2AGENT_MANAGED_BRIDGE"


def render_unit(
    home,
    *,
    recommended_shell=False,
    service=BRIDGE,
    legacy_backend=False,
    bridge=bridges.DESKTOP,
):
    runner = unit_quote(public_command()[0]).replace("$", "$$")
    runtime = ""
    if RUNTIME_ROOT in os.environ:
        root = unit_quote(str(instance_layout()[0]))
        runtime = f'Environment="{RUNTIME_ROOT}={root}"\n'
    if service == BACKEND:
        version = 1 if legacy_backend else 2
        return (
            f"# few-chat2agent managed backend v{version}\n"
            "[Unit]\nDescription=Few Chat2Agent local control plane\n\n"
            "[Service]\nType=notify\nNotifyAccess=main\nStandardInput=null\n"
            "TimeoutStartSec=90\nKillMode=process\n"
            f'Environment="HOME={unit_quote(str(home))}"\n'
            + runtime
            + f'ExecStart="{runner}" serve\n'
            "Restart=on-failure\nRestartSec=15\n"
            + ("" if legacy_backend else "RestartPreventExitStatus=78\n")
            + "\n[Install]\nWantedBy=default.target\n"
        )
    if service != BRIDGE:
        raise SetupError(f"Unknown service {service}")
    if bridges.validate_bridge(bridge) == bridges.NULL:
        return (
            "# few-chat2agent managed null bridge v1\n"
            f"[Unit]\nDescription={NULL_DESCRIPTION}\n"
            "StartLimitIntervalSec=5min\nStartLimitBurst=5\n\n"
            "[Service]\nType=notify\nNotifyAccess=main\nStandardInput=null\n"
            "TimeoutStartSec=90\nKillMode=process\n"
            f'Environment="HOME={unit_quote(str(home))}"\n'
            + runtime
            + f'Environment="{MANAGED_BRIDGE}=null"\n'
            f'ExecStart="{runner}" bridge --service\n'
            "Restart=always\nRestartSec=15\n\n[Install]\nWantedBy=default.target\n"
        )
    return (
        "# few-chat2agent managed unit v2\n"
        "[Unit]\nDescription=Desktop Commander Remote\n"
        "After=network-online.target\nWants=network-online.target\n"
        "StartLimitIntervalSec=5min\nStartLimitBurst=5\n\n"
        "[Service]\nType=exec\nStandardInput=null\nTimeoutStartSec=420\n"
        f'Environment="HOME={unit_quote(str(home))}"\n'
        + runtime
        + ('Environment="SHELL=/bin/sh"\n' if recommended_shell else "")
        + f'ExecStartPre="{runner}" bridge --update\n'
        f'ExecStart="{runner}" bridge --service\n'
        f'ExecStartPost="{runner}" bridge --readiness\n'
        f'ExecStopPost="{runner}" bridge --service-result\n'
        # Codex handoffs can outlive the bridge and share its service cgroup.
        "KillMode=process\n"
        "Restart=always\nRestartSec=15\n\n[Install]\nWantedBy=default.target\n"
    )


def read_regular(path, label):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None, None
    if not stat.S_ISREG(info.st_mode):
        raise SetupError(f"Refusing non-regular {label}")
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise SetupError(f"Refusing non-regular {label}")
        return stream.read(), info


def safe_path(path):
    if not path.is_absolute() or ".." in path.parts or path.is_symlink():
        raise SetupError(f"Unsafe component path: {path}")
    for parent in path.parents:
        try:
            info = parent.lstat()
        except FileNotFoundError:
            continue
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid not in (0, os.getuid())
            or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)
        ):
            raise SetupError(f"Unsafe component directory: {parent}")


def owned_file(path):
    safe_path(path)
    content, info = read_regular(path, str(path))
    if info is not None and (
        info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o022
    ):
        raise SetupError(f"Unsafe ownership or links: {path}")
    return content, info


def file_identity(info):
    return (
        info.st_dev,
        info.st_ino,
        info.st_uid,
        info.st_gid,
        info.st_mode,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
    )


def manager(*args, missing_ok=False):
    result = subprocess.run(
        ["systemctl", "--user", *args],
        capture_output=True,
        text=True,
        timeout=450 if args[0] == "start" else 30,
    )
    # Some managers return nonzero for a missing unit while supplying its properties.
    # The caller must still verify the complete not-found state.
    if result.returncode and not (
        missing_ok and result.returncode == 1 and result.stdout
    ):
        raise SetupError(
            f"systemctl {' '.join(args)} failed (exit {result.returncode}): "
            f"{result.stderr.strip()}",
            128 - result.returncode if result.returncode < 0 else result.returncode,
        )
    return result.stdout


def check_enablement(path, state):
    """Allow only the link created by enabling the rendered unit."""
    expected = path.parent / "default.target.wants" / path.name
    found = False

    # systemctl disable can remove aliases and dependency links throughout the
    # user unit directory. Inspect the tree without traversing directory links.
    def walk_error(error):
        raise error

    for directory, directories, files in os.walk(path.parent, onerror=walk_error):
        for name in (*directories, *files):
            entry = Path(directory) / name
            if entry.is_symlink():
                if name.endswith((".wants", ".requires", ".upholds")):
                    raise SetupError("Unsafe systemd dependency directory")
                if name == path.name or entry.resolve() == path:
                    if (
                        entry != expected
                        or entry.resolve() != path
                        or entry.lstat().st_uid != os.getuid()
                    ):
                        raise SetupError("Unexpected service enablement link")
                    found = True
            elif entry != path and name == path.name:
                raise SetupError("Unexpected service file or dependency")
    if found != (state == "enabled"):
        raise SetupError("Cannot verify service enablement links")


def managed_content(path, home):
    original, info = owned_file(path)
    variants = {os.fsencode(render_unit(home, service=path.name))}
    if path.name == BACKEND:
        variants.add(
            os.fsencode(render_unit(home, service=BACKEND, legacy_backend=True))
        )
    else:
        variants.add(os.fsencode(render_unit(home, recommended_shell=True)))
        variants.add(os.fsencode(render_unit(home, bridge=bridges.NULL)))
    if original is not None and original not in variants:
        raise SetupError(f"Refusing unverified or customized systemd unit: {path}")
    return original, info


def unit_preflight(path, home, *, installing=False, retry_reload=False):
    original, info = managed_content(path, home)
    pending = path.with_name(f".{path.name}.reload-pending")
    if os.path.lexists(pending) and not retry_reload:
        raise SetupError("Pending service reload; resolve it before uninstalling.")
    dependencies = (
        "ConsistsOf",
        "BoundBy",
        "RequiredBy",
        "RequisiteOf",
        "PropagatesStopTo",
        "TriggeredBy",
    )
    fields = (
        "FragmentPath",
        "LoadState",
        "UnitFileState",
        "DropInPaths",
        "Names",
        "NeedDaemonReload",
        "ActiveState",
        "MainPID",
        "Job",
        *dependencies,
    )
    output = manager(
        "show",
        "--all",
        *(f"--property={field}" for field in fields),
        path.name,
        missing_ok=original is None,
    )
    pairs = [line.split("=", 1) for line in output.splitlines()]
    if any(len(pair) != 2 for pair in pairs) or len(pairs) != len(fields):
        raise SetupError("Cannot verify systemd unit identity")
    state = dict(pairs)
    if set(state) != set(fields):
        raise SetupError("Cannot verify systemd unit identity")
    if state["Job"] not in ("", "0"):
        raise SetupError("A systemd job is pending for the service")
    if any(state[field] for field in dependencies):
        raise SetupError("Unverified systemd stop dependencies or triggers")
    pid = state["MainPID"]
    if (
        not pid.isascii()
        or not pid.isdigit()
        or (int(pid) > 0) != (state["ActiveState"] == "active")
    ):
        raise SetupError(f"Unverified service process for {path.name}")
    if retry_reload and state["ActiveState"] == "active":
        raise SetupError("Cannot verify active service with pending reload")
    if original is None:
        if (
            state["FragmentPath"]
            or state["LoadState"] != "not-found"
            or state["DropInPaths"]
            or state["ActiveState"] != "inactive"
            or state["UnitFileState"]
            or state["Names"] not in ("", path.name)
            or state["NeedDaemonReload"] != "no"
        ):
            raise SetupError("Unexpected systemd unit without managed file")
        if path.parent.exists():
            check_enablement(path, "disabled")
        return None, None, state
    allowed = {"enabled", "disabled"}
    if installing:
        allowed.add("enabled-runtime")
    if (
        state["FragmentPath"] != str(path)
        or state["LoadState"] != "loaded"
        or state["DropInPaths"]
        or state["Names"] != path.name
        or state["NeedDaemonReload"] not in (("no", "yes") if retry_reload else ("no",))
        or state["UnitFileState"] not in allowed
        or state["ActiveState"] not in ("active", "inactive", "failed")
    ):
        raise SetupError("Refusing unverified or customized systemd unit")
    if not os.access(path.parent, os.W_OK | os.X_OK):
        raise SetupError("Cannot remove the managed unit from its directory")
    check_enablement(path, state["UnitFileState"])
    return original, info, state


def verify_unit_unchanged(path, original, info):
    current, current_info = owned_file(path)
    if (
        current != original
        or current_info is None
        or file_identity(current_info) != file_identity(info)
    ):
        raise SetupError("Managed unit changed during component management")
