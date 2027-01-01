"""Plan, install or upgrade the managed hook and independent user services."""

import os
import pwd
import shlex
import sqlite3
import stat
import subprocess
import sys
from contextlib import ExitStack, closing
from pathlib import Path
from typing import NamedTuple

from few_chat2agent.deployment.linger import show_linger_warning
from few_chat2agent.deployment.systemd import (
    BACKEND,
    BRIDGE,
    SERVICES,
    SetupError,
    file_identity,
    manager,
    owned_file,
    render_unit,
    safe_path,
    setup_color,
    setup_success,
    unit_preflight,
    verify_unit_unchanged,
)
from few_chat2agent.shared import endpoint, process_identity, runtime_storage
from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared.bundle import (
    application_fingerprint,
    bundle_root,
    public_command,
)
from few_chat2agent.shared.config import bridges
from few_chat2agent.shared.file_operations import atomic_write, locked_directory
from few_chat2agent.worker.engines import handoff_config

CONVENTION = bundle_root() / "convention"
BEGIN = b"# BEGIN few-chat2agent reminder"
END = b"# END few-chat2agent reminder"


def setup_error(message):
    print(setup_color(message, "91", stream=sys.stderr), file=sys.stderr)


def setup_next_steps(mode):
    setup_success("Setup complete.")
    if (
        mode in ("--install-hook", "--install-all")
        and sys.stdin.isatty()
        and sys.stderr.isatty()
    ):
        from few_chat2agent.client.banner import show_reminder

        sys.stdout.flush()
        try:
            show_reminder(advise_linger=False)
        except (OSError, ValueError) as error:
            print(
                f"Reminder unavailable: {error}. Run few-chat2agent banner.",
                file=sys.stderr,
            )


def hook_content(original):
    executable = os.fsencode(shlex.quote(public_command()[0]))
    reminder = executable
    interpreter = os.fsencode(shlex.quote(sys.executable))
    if runtime_context.RUNTIME_ROOT in os.environ:
        root = shlex.quote(str(runtime_context.instance_layout()[0]))
        reminder = os.fsencode(f"{runtime_context.RUNTIME_ROOT}={root} ") + reminder
    bundle = os.fsencode(shlex.quote(str(CONVENTION.parent)))
    block = (
        BEGIN
        + b"\ncase $- in *i*) if command -v python3 >/dev/null 2>&1; then\n"
        + b"  if [[ -x "
        + executable
        + b" && -x "
        + interpreter
        + b" ]]; then "
        + reminder
        + b" banner --hook;\n"
        + b'  else printf "Application environment unavailable. Run uv tool install --editable . in %s explicitly.\\n" '
        + bundle
        + b" >&2; fi\n"
        + b"fi ;; esac\n"
        + END
        + b"\n"
    )
    inside = found = False
    output = []
    # Split only on LF so bytes such as CR in unmanaged lines are preserved.
    lines = original.split(b"\n")
    for index, line in enumerate(lines):
        newline = b"\n" if index < len(lines) - 1 else b""
        if line == BEGIN:
            if inside:
                raise SetupError("Malformed reminder block in .bashrc", 2)
            inside = True
            if not found:
                output.append(block)
                found = True
        elif line == END:
            if not inside:
                raise SetupError("Malformed reminder block in .bashrc", 2)
            inside = False
        elif not inside:
            output.append(line + newline)
    if inside:
        raise SetupError("Malformed reminder block in .bashrc", 2)
    if not found:
        if original and not original.endswith(b"\n"):
            output.append(b"\n")
        output.append(block)
    return b"".join(output)


def outside_bridge(operation):
    bridge_variables = (
        "FEW_CHAT2AGENT_CHECKOUT",
        "FEW_CHAT2AGENT_EXECUTABLE",
        "FEW_CHAT2AGENT_CONVERSATION",
    )
    if any(name in os.environ for name in bridge_variables):
        raise SetupError(
            f"{operation} requires the human's terminal, outside the bridge."
        )


def human_terminal(operation):
    outside_bridge(operation)
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        raise SetupError(
            f"{operation} requires the human's terminal, outside the bridge."
        )


def hook_preflight(path):
    original, info = owned_file(path)
    if original is None:
        return None, None, None
    block = hook_content(b"")
    if BEGIN not in original and END not in original:
        return original, info, original
    if original.count(BEGIN) != original.count(END):
        raise SetupError("Malformed reminder block in .bashrc", 2)
    if (
        original.count(BEGIN) != 1
        or original.count(END) != 1
        or original.count(block) != 1
    ):
        raise SetupError("Refusing malformed or customized reminder block in .bashrc")
    offset = original.index(block)
    if offset and original[offset - 1 : offset] != b"\n":
        raise SetupError("Refusing ambiguous reminder block in .bashrc")
    if info.st_gid not in {os.getegid(), *os.getgroups()}:
        raise SetupError("Cannot preserve .bashrc group ownership")
    if not os.access(path.parent, os.W_OK | os.X_OK):
        raise SetupError("Cannot replace .bashrc in its directory")
    return original, info, original.replace(block, b"", 1)


def install_hook(home):

    path = home / ".bashrc"
    with locked_directory(home, nonblocking=True) as directory:
        original, info, _ = hook_preflight(path)
        desired = hook_content(original or b"")
        if original == desired:
            setup_success("Reminder hook up to date.")
        else:
            mode = stat.S_IMODE(info.st_mode) if info else 0o600
            atomic_write(
                path, desired, directory, mode, group=info.st_gid if info else None
            )
            setup_success("Reminder hook installed in ~/.bashrc.")


def confirm_restart(names, *, switch=None):
    human_terminal("Service restart")
    if (
        os.getuid() != os.geteuid()
        or os.environ.get("HOME") != pwd.getpwuid(os.getuid()).pw_dir
    ):
        raise SetupError("Cannot verify worker account HOME for service restart")
    print(
        "Finish all work and exclude new work until setup completes.", file=sys.stderr
    )
    if switch:
        effect = (
            "enable remote access"
            if switch == bridges.DESKTOP
            else "disable remote access"
        )
        print(f"Switch {BRIDGE} to {switch} and {effect}.", file=sys.stderr)
    if BRIDGE in names:
        print("Restarting the bridge disconnects remote sessions.", file=sys.stderr)
    action = f"Restart {', '.join(names)}" if names else f"Replace {BRIDGE}"
    try:
        answer = input(setup_color(f"{action}? Type RESTART to continue: ", "93"))
    except (EOFError, KeyboardInterrupt):
        return False
    return answer.strip() == "RESTART"


def offline_plan(data, *, null_only=False):
    from few_chat2agent.server.persistence import control_plane, migrations

    scripts = migrations.ScriptDirectory.from_config(migrations.configuration())
    head = migrations.current_head(scripts)
    path = data / endpoint.DATABASE
    with endpoint.namespace(data, inspect_only=True):
        revision = None
        if runtime_storage.present(path):
            with closing(
                sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
            ) as db:
                revision = migrations.classify(db, scripts)
                if revision is not None and null_only:
                    control_plane.verify_null_history(db)
                pending_boot = revision == head and control_plane.offline_boot_change(
                    db, path
                )
                if revision is not None and not control_plane.quiescent(db):
                    if pending_boot:
                        return f"Current Alembic revision {head}. Reconcile interrupted work at backend startup."
                    raise SetupError("Backend has active or unresolved work")
        if revision is None:
            if runtime_storage.present(data / "execution") or runtime_storage.present(
                data / "backups"
            ):
                raise SetupError(
                    "Missing or pristine database with execution or backup evidence"
                )
            return f"Create fresh Alembic revision {head}."
        if revision != head:
            return f"Back up and upgrade Alembic revision {revision} to {head}."
        return f"Current Alembic revision {head}. No migration."


class BackendPlan(NamedTuple):
    description: str
    restart_required: bool


class SetupTarget(NamedTuple):
    directory: Path
    home: Path
    fingerprint: str
    null_only: bool


def live_plan(data, pid, fingerprint) -> BackendPlan:
    from few_chat2agent.client.transport import Client
    from few_chat2agent.server.persistence import migrations
    from few_chat2agent.shared.contracts.wire import SetupStatus

    with runtime_storage.directory(data) as fd:
        names = endpoint.validate_layout(data, fd)
        if endpoint.DATABASE not in names:
            raise SetupError("Missing live backend database")
    status = Client(data).setup_status(pid)
    if not status.idle:
        raise SetupError("Backend has active or unresolved work")
    if not isinstance(status, SetupStatus):
        return BackendPlan(
            "Older backend. Verify offline after shutdown. "
            "Back up and upgrade supported predecessors to the current schema.",
            True,
        )
    scripts = migrations.ScriptDirectory.from_config(migrations.configuration())
    head = migrations.current_head(scripts)
    if status.revision != head:
        if status.revision not in {step.revision for step in scripts.walk_revisions()}:
            raise SetupError("Unsupported live Alembic revision")
        return BackendPlan(
            f"Back up and upgrade Alembic revision {status.revision} to {head}.",
            True,
        )
    changed = status.fingerprint != fingerprint
    return BackendPlan(f"Current Alembic revision {head}. No migration.", changed)


class Unit(NamedTuple):
    content: bytes | None
    info: tuple | None
    state: dict
    identity: dict | None
    pending: bytes | None
    backup: bytes | None


def inspect_units(directory, home):
    units = {}
    for name in SERVICES:
        path = directory / name
        marker = path.with_name(f".{name}.reload-pending")
        pending = owned_file(marker)[0]
        if pending not in (None, b""):
            raise SetupError(f"Unverified reload marker: {marker}")
        backup = owned_file(path.with_suffix(".service.backup"))[0]
        original, info, state = unit_preflight(
            path, home, installing=True, retry_reload=pending is not None
        )
        if pending is not None and original is None:
            raise SetupError(f"Pending reload without managed unit: {path}")
        pid = int(state["MainPID"])
        identity = process_identity.worker_identity(pid) if pid else None
        units[name] = Unit(
            original,
            file_identity(info) if info else None,
            state,
            identity,
            pending,
            backup,
        )
    return units


def inspect_backend(
    target: SetupTarget, data: Path | None, units: dict[str, Unit]
) -> BackendPlan:
    pid = int(units[BACKEND].state["MainPID"])
    if data is None:
        if any(unit.identity for unit in units.values()):
            raise SetupError("Active service without verified runtime ownership")
        from few_chat2agent.server.persistence import migrations

        head = migrations.current_head()
        return BackendPlan(
            f"Commission runtime and create fresh Alembic revision {head}.", False
        )
    if pid:
        return live_plan(data, pid, target.fingerprint)
    return BackendPlan(offline_plan(data, null_only=target.null_only), False)


def check_plan(
    target: SetupTarget, data: Path, units: dict[str, Unit], expected: BackendPlan
):
    directory, home = target.directory, target.home
    if (
        inspect_units(directory, home) != units
        or runtime_context.installed_data(require_claimed=True) != data
    ):
        raise SetupError("Managed service or runtime identity changed during setup")
    if (
        inspect_backend(target, data, units) != expected
        or application_fingerprint() != target.fingerprint
    ):
        raise SetupError("Backend upgrade plan changed during setup")
    if inspect_units(directory, home) != units:
        raise SetupError("Service identity changed during inspection")


def publish_units(directory, fd, units, desired):
    pending = set()
    for name, content in desired.items():
        path = directory / name
        original, info, _, _, marker, backup = units[name]
        reload = path.with_name(f".{name}.reload-pending")
        if marker is not None:
            pending.add(reload)
        if original == content:
            continue
        if original is not None:
            if info is None:
                raise SetupError(f"Missing managed unit identity: {path}")
            current, properties = owned_file(path)
            if (
                current != original
                or properties is None
                or file_identity(properties) != info
            ):
                raise SetupError(f"Managed unit changed: {path}")
            if backup is None:
                atomic_write(
                    path.with_suffix(".service.backup"),
                    original,
                    fd,
                    stat.S_IMODE(properties.st_mode),
                    times=(properties.st_atime_ns, properties.st_mtime_ns),
                )
        elif os.path.lexists(path):
            raise SetupError(f"Unit appeared during setup: {path}")
        atomic_write(reload, b"", fd)
        pending.add(reload)
        atomic_write(path, content, fd)
        setup_success(f"{name} installed/updated.")
    if pending:
        try:
            manager("daemon-reload")
        except (OSError, SetupError, subprocess.SubprocessError):
            setup_error(
                "User manager reload failed. Retry few-chat2agent setup --install-service."
            )
            raise
        for marker in pending:
            marker.unlink(missing_ok=True)
        os.fsync(fd)
        setup_success("User manager daemon reloaded.")


def configure_shell(home, path, *, initial_only):
    from few_chat2agent.bridges.desktop_commander.shell_config import (
        configure_default_shell,
    )

    return configure_default_shell(
        home, path, initial_only=initial_only, existing_only=not initial_only
    )


def activate(
    target: SetupTarget,
    data: Path,
    units: dict[str, Unit],
    desired: dict[str, bytes],
    selected: str,
):
    directory, home = target.directory, target.home
    null_only = target.null_only
    for name in SERVICES:
        path = directory / name
        if name == BRIDGE:
            if selected == bridges.DESKTOP:
                configure_shell(home, path, initial_only=False)
            else:
                setup_success("Null bridge (local only).")
        content, info, state = unit_preflight(path, home, installing=True)
        if content != desired[name] or info is None:
            raise SetupError(f"Unexpected installed unit: {path}")
        if state["UnitFileState"] != "enabled":
            manager("enable", name)
            state = unit_preflight(path, home, installing=True)[2]
            if state["UnitFileState"] != "enabled":
                raise SetupError(f"Persistent enablement unconfirmed for {name}")
            setup_success(f"{name} enabled.")
        verify_unit_unchanged(path, content, info)
        if state["ActiveState"] == "active":
            if (
                state["MainPID"] != units[name].state["MainPID"]
                or process_identity.worker_identity(int(state["MainPID"]))
                != units[name].identity
            ):
                raise SetupError(f"Unexpected active service: {name}")
            setup_success(f"{name} already active. Restart skipped.")
            continue
        if units[name].identity is not None:
            raise SetupError(f"Active service changed during setup: {name}")
        if name == BACKEND:
            if runtime_context.installed_data(require_claimed=True) != data:
                raise SetupError("Runtime changed before activation")
            print(
                f"Backend startup: {offline_plan(data, null_only=null_only)}",
                flush=True,
            )
        if null_only:
            if (
                runtime_context.installed_data(require_claimed=True, null_only=True)
                != data
            ):
                raise SetupError("Runtime changed before activation")
            handoff_config.load_null_only()
        manager("start", name)
        state = unit_preflight(path, home, installing=True)[2]
        if state["ActiveState"] != "active" or state["UnitFileState"] != "enabled":
            raise SetupError(f"Activation unconfirmed for {name}")
        verify_unit_unchanged(path, content, info)
        pid = int(state["MainPID"])
        identity = process_identity.worker_identity(pid)
        if null_only:
            verify_null_process(
                name,
                Unit(content, file_identity(info), state, identity, None, None),
                data,
            )
        if name == BACKEND:
            if live_plan(data, pid, target.fingerprint).restart_required:
                raise SetupError("Backend readiness or migration unconfirmed")
            if (
                unit_preflight(path, home, installing=True)[2] != state
                or process_identity.worker_identity(pid) != identity
            ):
                raise SetupError("Backend changed during readiness verification")
            setup_success(f"{name} started and ready.")
        elif selected == bridges.NULL:
            setup_success("Null bridge ready (local service only).")
        else:
            setup_success(f"{name} active. Any configured readiness probe completed.")


def verify_null_process(name, unit, data):
    pid = int(unit.state["MainPID"])
    proc = Path(f"/proc/{pid}")
    args = ("serve",) if name == BACKEND else ("bridge", "--service")
    expected = [os.fsencode(arg) for arg in public_command(*args)]
    command = (proc / "cmdline").read_bytes().split(b"\0")
    environment = (proc / "environ").read_bytes().split(b"\0")
    root = os.fsencode(runtime_context.RUNTIME_ROOT + "=" + str(data.parent))
    roots = [
        entry
        for entry in environment
        if entry.startswith(b"FEW_CHAT2AGENT_RUNTIME_ROOT=")
    ]
    bridges_seen = [
        entry
        for entry in environment
        if entry.startswith(b"FEW_CHAT2AGENT_MANAGED_BRIDGE=")
    ]
    if (
        proc.stat().st_uid != os.getuid()
        or not os.path.samefile(proc / "exe", sys.executable)
        or command[1:] != [*expected, b""]
        or not command[0]
        or roots != ([root] if runtime_context.RUNTIME_ROOT in os.environ else [])
        or os.fsencode("HOME=" + os.environ["HOME"]) not in environment
        or bridges_seen
        != ([b"FEW_CHAT2AGENT_MANAGED_BRIDGE=null"] if name == BRIDGE else [])
        or process_identity.worker_identity(pid) != unit.identity
    ):
        raise SetupError(f"Unverified null-only process for {name}")


def verify_null_installation(
    directory, home, units, data, *, require_pair=False, locked_home=None
):
    outside_bridge("Null-only lifecycle")
    if os.getuid() != os.geteuid() or home != Path(pwd.getpwuid(os.getuid()).pw_dir):
        raise SetupError("Cannot verify worker account HOME")
    if directory != home / ".config/systemd/user":
        raise SetupError("Null-only lifecycle requires the account systemd directory")
    safe_path(directory)
    settings = handoff_config.load_null_only()
    root, checkout = runtime_context.instance_layout()
    if checkout is not None and runtime_storage.present(home / runtime_storage.BINDING):
        raise SetupError("Conflicting account binding for explicit instance")
    names = set()
    if data is None:
        if runtime_storage.present(root / "data"):
            raise SetupError("Existing data without null-only ownership")
        original, _, desired = hook_preflight(home / ".bashrc")
        if original != desired:
            raise SetupError("Existing reminder without null-only ownership")
    else:
        if (
            runtime_context.installed_data(
                require_claimed=True, null_only=True, locked_home=locked_home
            )
            != data
        ):
            raise SetupError("Null-only runtime identity changed")
        with runtime_storage.directory(data) as fd:
            names = endpoint.validate_layout(data, fd)
        if names & {
            "desktop-commander",
            "model-catalog.json",
            "quota.json",
            "SELFCARE",
            "manifests",
        }:
            raise SetupError("Conflicting native or maintenance artifacts")
    installed = {name for name, unit in units.items() if unit.content is not None}
    if (installed and (data is None or installed != set(SERVICES))) or (
        require_pair and not installed
    ):
        raise SetupError("Expected a complete bound null-only service pair")
    if installed and endpoint.DATABASE not in names:
        raise SetupError("Missing database for installed null-only services")
    for name, unit in units.items():
        expected = os.fsencode(render_unit(home, service=name, bridge=bridges.NULL))
        allowed = {None, expected}
        if name == BACKEND:
            allowed.add(
                os.fsencode(render_unit(home, service=name, legacy_backend=True))
            )
        if (
            unit.content not in allowed
            or unit.backup not in allowed
            or unit.pending is not None
        ):
            raise SetupError(f"Conflicting null-only unit or backup for {name}")
        if unit.backup is not None and data is None:
            raise SetupError("Existing backup without null-only ownership")
        if unit.state["ActiveState"] == "failed":
            raise SetupError(f"Unresolved failed service for {name}")
        if unit.identity:
            if data is None:
                raise SetupError("Active service without ownership")
            verify_null_process(name, unit, data)
    return settings


def install_service(
    directory, home, *, dry_run=False, hook=False, settings=None, start_only=False
):
    selected = settings.bridge if settings is not None else bridges.DESKTOP
    null_only = settings is not None and settings.null_only
    safe_path(directory)
    with ExitStack() as held:
        units = inspect_units(directory, home)
        try:
            data = runtime_context.installed_data(require_claimed=True)
        except runtime_storage.MissingOwnership:
            data = None
        if null_only:
            if (
                verify_null_installation(
                    directory, home, units, data, require_pair=start_only
                )
                != settings
            ):
                raise SetupError("Null-only configuration changed")
        target = SetupTarget(directory, home, application_fingerprint(), null_only)
        expected = inspect_backend(target, data, units)
        print(f"Backend: {expected.description}")
        backend_update = units[BACKEND].content != os.fsencode(
            render_unit(home, service=BACKEND)
        )
        if (
            backend_update
            and units[BACKEND].backup not in (None, units[BACKEND].content)
            and units[BACKEND].content is not None
        ):
            raise SetupError(
                "Preserve existing backend backup and resolve before upgrade"
            )
        bridge = units[BRIDGE]
        switching = bridge.content is not None and (
            (bridge.content == os.fsencode(render_unit(home, bridge=bridges.NULL)))
            != (selected == bridges.NULL)
        )
        if switching and bridge.backup not in (None, bridge.content):
            raise SetupError(
                "Preserve existing bridge backup and resolve before upgrade"
            )
        if start_only and (
            backend_update
            or expected.restart_required
            or any(unit.state["UnitFileState"] != "enabled" for unit in units.values())
        ):
            raise SetupError("Run setup --null-only before starting this pair")
        if dry_run:
            for name in SERVICES:
                action = (
                    "install"
                    if units[name].content is None
                    else "verified managed unit"
                )
                if (
                    name == BACKEND
                    and backend_update
                    and units[name].content is not None
                ):
                    action = "upgrade managed backend v1 to v2 and preserve unit backup"
                if name == BRIDGE and switching:
                    action = f"switch to {selected}, preserve unit backup and require confirmation"
                if units[name].identity:
                    action += (
                        (
                            ", restart authorized by --null-only"
                            if null_only
                            else ", restart requires confirmation"
                        )
                        if (
                            name == BACKEND
                            and (backend_update or expected.restart_required)
                        )
                        or (name == BRIDGE and switching)
                        else ", active"
                    )
                elif units[name].pending is not None:
                    action += ", retry reload and start"
                else:
                    action += ", start"
                print(f"{name}: {action}")
            return
        if null_only:

            def confirm_fresh():
                current = inspect_units(directory, home)
                return (
                    current == units
                    and verify_null_installation(directory, home, current, None)
                    == settings
                )

            commissioned = runtime_context.commission_setup(
                confirm_fresh, null_only=True
            )
        else:
            commissioned = runtime_context.commission_setup(confirm_runtime_ownership)
        if data is None:
            data = commissioned
            expected = inspect_backend(target, data, units)
        elif commissioned != data:
            raise SetupError("Runtime changed during commissioning")
        directory.mkdir(parents=True, exist_ok=True)
        fd = held.enter_context(locked_directory(directory, nonblocking=True))
        if inspect_units(directory, home) != units:
            raise SetupError("Managed units changed during commissioning")
        shell = False
        if selected == bridges.DESKTOP and not switching:
            shell = configure_shell(home, directory / BRIDGE, initial_only=True)
        desired = {
            name: os.fsencode(
                render_unit(
                    home, service=name, recommended_shell=shell, bridge=selected
                )
            )
            for name in SERVICES
        }
        restart = [
            name
            for name in reversed(SERVICES)
            if units[name].identity
            and (
                units[name].content != desired[name]
                or (name == BACKEND and expected.restart_required)
            )
        ]
        if (
            bridge.content is not None
            and bridge.content != desired[BRIDGE]
            and bridge.backup not in (None, bridge.content)
        ):
            raise SetupError(
                "Preserve existing bridge backup and resolve before upgrade"
            )
        if restart:
            print(
                f"Restart required: {', '.join(restart)}. {expected.description}",
                flush=True,
            )
        if null_only:
            confirmed = True
        elif switching:
            confirmed = confirm_restart(restart, switch=selected)
        else:
            confirmed = not restart or confirm_restart(restart)
        if not confirmed:
            raise SetupError("Service restart requires explicit human confirmation")
        execution = data / "execution"
        if runtime_storage.present(execution):
            gate = held.enter_context(runtime_storage.directory(execution))
            locked = held.enter_context(locked_directory(execution, nonblocking=True))
            if not os.path.samestat(os.fstat(gate), os.fstat(locked)):
                raise SetupError("Execution gate identity changed")
        elif units[BACKEND].identity:
            raise SetupError("Missing active execution gate")
        check_plan(target, data, units, expected)
        if null_only:
            if verify_null_installation(directory, home, units, data) != settings:
                raise SetupError("Null-only configuration changed")
        elif settings is not None and handoff_config.load() != settings:
            raise SetupError("Configuration changed during setup")
        if switching and selected == bridges.DESKTOP:
            if configure_shell(home, directory / BRIDGE, initial_only=True):
                desired[BRIDGE] = os.fsencode(render_unit(home, recommended_shell=True))
        for name in restart:
            manager("stop", name)
            after = inspect_units(directory, home)
            if (
                after[name].state["ActiveState"] != "inactive"
                or after[name].content != units[name].content
                or after[name].info != units[name].info
                or after[name].backup != units[name].backup
                or after[name].pending != units[name].pending
            ):
                raise SetupError(f"Unconfirmed stop for {name}")
            if any(after[other] != units[other] for other in SERVICES if other != name):
                raise SetupError("Other service changed during shutdown")
            units = after
            setup_success(f"Stopped {name}.")
            if name == BACKEND:
                print(
                    f"Offline verification: {offline_plan(data, null_only=null_only)}"
                )
            else:
                check_plan(target, data, units, expected)
        if hook:
            install_hook(home)
        if (
            inspect_units(directory, home) != units
            or runtime_context.installed_data(require_claimed=True) != data
            or (
                settings is not None
                and (
                    handoff_config.load_null_only()
                    if null_only
                    else handoff_config.load()
                )
                != settings
            )
        ):
            raise SetupError("Managed units or runtime changed before publication")
        if (
            null_only
            and verify_null_installation(directory, home, units, data) != settings
        ):
            raise SetupError("Null-only configuration changed")
        publish_units(directory, fd, units, desired)
        activate(target, data, units, desired, selected)


def confirm_runtime_ownership():
    if not sys.stdin.isatty():
        return False
    print(
        "First runtime setup: confirm no other installation is using this worker "
        "and all previous tasks and reservations have been resolved.",
        file=sys.stderr,
    )
    try:
        return (
            input(
                setup_color("Commission this checkout? Type YES to continue: ", "93")
            ).strip()
            == "YES"
        )
    except (EOFError, KeyboardInterrupt):
        return False


def main(mode, *, null_only=False, start_only=False):
    if mode not in (
        "--install-all",
        "--install-service",
        "--install-hook",
        "--dry-run",
    ):
        raise SetupError("Unknown setup mode", 2)
    if not os.environ.get("HOME"):
        raise SetupError("Setup requires HOME to be set.")
    from few_chat2agent.shared.config.backends import NULL

    try:
        if null_only:
            outside_bridge("Null-only setup")
            if mode == "--install-hook":
                raise SetupError("Null-only setup requires the service pair")
            settings = handoff_config.load_null_only()
        else:
            settings = handoff_config.load()
    except (OSError, ValueError) as error:
        if mode != "--dry-run":
            raise
        setup_error(f"Configuration unavailable: {error}")
        return 1
    if settings.bridge == bridges.NULL:
        print("Null bridge (local only, no remote access).")
    if settings.backend == NULL:
        print("Null synthetic execution. Model catalog: Not implemented")
    else:
        from few_chat2agent.worker.engines.codex import settings as codex_settings

        for line in codex_settings.model_lines(settings):
            print(line)
    home = Path(os.environ["HOME"])
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    directory = config / "systemd/user"
    profiles = (
        ("hook", "service")
        if mode in ("--install-all", "--dry-run")
        else ("hook" if mode == "--install-hook" else "service",)
    )
    results = []
    for profile in profiles:
        print(flush=True)
        results.append(
            subprocess.run(public_command("requirements", profile)).returncode
        )
    print(flush=True)
    result = next((128 - code if code < 0 else code for code in results if code), 0)
    if mode == "--dry-run":
        print(
            f"Dry run. Review the reminder in {home / '.bashrc'} and runtime commissioning."
        )
        if settings.bridge == bridges.DESKTOP:
            print(
                "Offer the Desktop Commander shell preference during interactive setup."
            )
        for name in SERVICES:
            print(f"Target: {directory / name}")
            print(render_unit(home, service=name, bridge=settings.bridge), end="")
        print("Reload changed units, enable services and start backend before bridge.")
    if result and mode != "--dry-run":
        return result

    try:
        if mode != "--install-service":
            hook_preflight(home / ".bashrc")
        if mode == "--install-hook":
            runtime_context.commission_setup(confirm_runtime_ownership)
            install_hook(home)
        else:
            install_service(
                directory,
                home,
                dry_run=mode == "--dry-run",
                hook=mode == "--install-all",
                settings=settings,
                **({"start_only": True} if start_only else {}),
            )
            if mode == "--dry-run":
                return result
    except (
        OSError,
        ValueError,
        SetupError,
        subprocess.SubprocessError,
        sqlite3.Error,
        RuntimeError,
    ) as error:
        if mode == "--dry-run":
            setup_error(
                f"Setup preview blocked: {error}. Preserve existing state. Unsupported legacy data requires an explicit migration decision."
            )
            return result or 1
        setup_error(
            "Partial setup: review completed steps, service status and backend journal before retrying."
        )
        raise SetupError(
            f"{error}. Preserve existing state. Unsupported legacy data requires an explicit migration decision.",
            getattr(error, "code", 2),
        ) from error
    setup_next_steps(mode)
    show_linger_warning(sys.stdout)
    return 0
