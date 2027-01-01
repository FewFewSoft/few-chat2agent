"""Remove only the verified managed bootstrap components."""

import os
import pwd
import sqlite3
import stat
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

from few_chat2agent.deployment import setup
from few_chat2agent.deployment.purge_data import prepared_purge
from few_chat2agent.deployment.systemd import (
    BACKEND,
    SERVICES,
    check_enablement,
    file_identity,
    manager,
    unit_preflight,
    verify_unit_unchanged,
)
from few_chat2agent.shared import endpoint, runtime_storage
from few_chat2agent.shared.file_operations import atomic_write, locked_directory


def human_terminal():
    setup.human_terminal("Uninstall")


def confirm_uninstall(data):
    print(
        "Uninstall removes the managed reminder and both user services.",
        file=sys.stderr,
    )
    print("Finish all work first. The bridge may disconnect.", file=sys.stderr)
    try:
        if data is not None:
            print(f"PURGE permanently deletes all contents of: {data}", file=sys.stderr)
            print("Stop all work and maintenance before continuing.", file=sys.stderr)
            return input("Type PURGE to continue: ").strip() == "PURGE"
        return input("Proceed with uninstall? [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def verify_quiescence(held, data, state, *, null_only=False):
    from few_chat2agent.client.transport import Client
    from few_chat2agent.server.persistence.control_plane import offline_quiescent

    if state["ActiveState"] == "active":
        execution = data / "execution"
        held.enter_context(runtime_storage.directory(execution))
        held.enter_context(locked_directory(execution, nonblocking=True))
        if not Client(data).quiescent(int(state["MainPID"])):
            raise setup.SetupError("Backend has active or unresolved work")
    else:
        held.enter_context(endpoint.namespace(data, inspect_only=True))
        path = data / endpoint.DATABASE
        if runtime_storage.present(path):
            if not offline_quiescent(path, null_only=null_only):
                raise setup.SetupError("Backend has active or unresolved work")
        elif runtime_storage.present(data / "execution"):
            raise setup.SetupError("Execution data without a verified database")


def maintenance_quiescence():
    """Read-only inspection of the selected commissioned backend instance."""
    home = Path(os.environ.get("HOME", ""))
    if os.getuid() != os.geteuid() or home != Path(pwd.getpwuid(os.getuid()).pw_dir):
        raise ValueError("Cannot verify worker account HOME")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    unit = config / "systemd/user" / BACKEND
    try:
        data = setup.runtime_context.installed_data()
        original, info, state = unit_preflight(unit, home)
        with ExitStack() as held:
            verify_quiescence(held, data, state)
            current, current_info, current_state = unit_preflight(unit, home)
            if (
                current != original
                or current_state != state
                or (
                    info is not None
                    and (
                        current_info is None
                        or file_identity(current_info) != file_identity(info)
                    )
                )
            ):
                raise ValueError("Backend changed during quiescence inspection")
    except (setup.SetupError, sqlite3.Error) as error:
        raise ValueError(str(error)) from error
    print("IDLE")


def remove_services(units, unit_fd, home, completed, *, stop_only=False, verified=None):
    for path, (content, info, state) in units.items():
        verify_unit_unchanged(path, content, info)
        if state["ActiveState"] != "inactive":
            if verified is not None:
                current = setup.inspect_units(path.parent, home)[path.name]
                if current != verified[path.name]:
                    raise setup.SetupError("Service identity changed before stop")
            manager("stop", path.name)
            verify_unit_unchanged(path, content, info)
            if unit_preflight(path, home)[2]["ActiveState"] != "inactive":
                raise setup.SetupError(f"Unconfirmed stop for {path.name}")
            completed.append(f"{path.name} service stopped")
            print(f"Stopped {path.name}.", flush=True)
    if stop_only:
        return
    for path, (content, info, state) in units.items():
        verify_unit_unchanged(path, content, info)
        if state["UnitFileState"] == "enabled":
            manager("disable", "--no-reload", path.name)
            completed.append(f"{path.name} service disabled")
            print(f"Disabled {path.name}.", flush=True)
    for path, (content, info, _) in units.items():
        verify_unit_unchanged(path, content, info)
        check_enablement(path, "disabled")
    for path, (content, info, _) in units.items():
        verify_unit_unchanged(path, content, info)
        path.unlink()
        completed.append(f"{path.name} unit removed")
        print(f"Removed {path.name}. User manager reload pending.", flush=True)
        os.fsync(unit_fd)
    manager("daemon-reload")
    completed.append("user manager reloaded")
    print("User manager reloaded.", flush=True)
    if any(os.path.lexists(path) for path in units):
        raise setup.SetupError("Managed unit appeared after reload")


def main(*, purge=False, null_only=False, stop_only=False):
    if null_only:
        if purge:
            raise setup.SetupError("Null-only lifecycle cannot purge data")
        setup.outside_bridge("Null-only lifecycle")
        setup.handoff_config.load_null_only()
    else:
        if stop_only:
            raise setup.SetupError("Stop requires --null-only")
        human_terminal()
    if not os.environ.get("HOME"):
        raise setup.SetupError("Uninstall requires HOME to be set")
    home = Path(os.environ["HOME"])
    if os.getuid() != os.geteuid() or home != Path(pwd.getpwuid(os.getuid()).pw_dir):
        raise setup.SetupError("Cannot verify the worker account HOME for uninstall")
    path = home / ".bashrc"
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    directory = config / "systemd/user"
    paths = [directory / name for name in reversed(SERVICES)]
    original, _, desired = setup.hook_preflight(path)
    units = {unit: unit_preflight(unit, home) for unit in paths}
    installed = {unit for unit in units if units[unit][0] is not None}
    data = None
    external = False
    if purge:
        data = setup.bundle_root() / "data"
        if setup.runtime_context.RUNTIME_ROOT in os.environ:
            data = setup.runtime_context.installed_data()
            external = data.parent != setup.bundle_root()
    verified = None
    if null_only:
        backend_data = setup.runtime_context.installed_data(
            require_claimed=True, null_only=True
        )
        verified = setup.inspect_units(directory, home)
        settings = setup.verify_null_installation(
            directory, home, verified, backend_data, require_pair=True
        )
    if original == desired and not installed and data is None:
        print("No managed components installed.")
        return 0
    if not null_only and not confirm_uninstall(data):
        print("Uninstall cancelled.")
        return 0
    if not null_only:
        backend_data = None
        if directory / BACKEND in installed:
            backend_data = setup.runtime_context.installed_data()
    with ExitStack() as held:
        home_fd = held.enter_context(locked_directory(home, nonblocking=True))
        if installed:
            unit_fd = held.enter_context(locked_directory(directory, nonblocking=True))
        original, info, desired = setup.hook_preflight(path)
        units = {unit: unit_preflight(unit, home) for unit in paths}
        if installed != {unit for unit in units if units[unit][0] is not None}:
            raise setup.SetupError("Services changed during preflight; retry uninstall")
        purge_contents = (
            held.enter_context(prepared_purge(data, external=external))
            if data is not None
            else None
        )
        completed = []
        try:
            if backend_data is not None:
                if purge:
                    if (
                        backend_data != data
                        or units[directory / BACKEND][2]["ActiveState"] == "active"
                    ):
                        raise setup.SetupError(
                            "Purge requires a verified offline backend"
                        )
                else:
                    verify_quiescence(
                        held,
                        backend_data,
                        units[directory / BACKEND][2],
                        null_only=null_only,
                    )
            if null_only:
                current = setup.inspect_units(directory, home)
                if (
                    current != verified
                    or setup.verify_null_installation(
                        directory,
                        home,
                        current,
                        backend_data,
                        require_pair=True,
                        locked_home=home_fd,
                    )
                    != settings
                ):
                    raise setup.SetupError("Null-only installation changed")
                if any(
                    units[directory / name][2] != unit.state
                    for name, unit in current.items()
                ):
                    raise setup.SetupError("Service state changed during verification")
            if installed:
                remove_services(
                    {unit: units[unit] for unit in paths if unit in installed},
                    unit_fd,
                    home,
                    completed,
                    stop_only=stop_only,
                    verified=verified,
                )
            if stop_only:
                print("Managed services stopped.")
                return 0
            if original != desired:
                current, current_info, _ = setup.hook_preflight(path)
                if (
                    current != original
                    or current_info is None
                    or file_identity(current_info) != file_identity(info)
                ):
                    raise setup.SetupError("Reminder changed during uninstall")
                atomic_write(
                    path,
                    desired,
                    home_fd,
                    stat.S_IMODE(info.st_mode),
                    group=info.st_gid,
                )
                completed.append("reminder removed")
            if purge_contents is not None:
                completed.append("data purge started")
                purge_contents()
                completed.append("data purged")
        except (
            OSError,
            ValueError,
            setup.SetupError,
            subprocess.SubprocessError,
            sqlite3.Error,
            RuntimeError,
        ) as error:
            raise setup.SetupError(
                f"Uninstall incomplete; completed: {', '.join(completed) or 'none confirmed'}. {error}"
            ) from error
    print("Managed bootstrap components removed.")
    return 0
