"""Remove only the verified managed bootstrap components."""

import os
import pwd
import stat
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

from few_chat2agent.system import setup_bootstrap as setup
from few_chat2agent.system.purge_data import prepared_purge

SERVICE = "desktop-commander.service"


def human_terminal():
    bridge_variables = (
        "FEW_CHAT2AGENT_CHECKOUT",
        "FEW_CHAT2AGENT_EXECUTABLE",
        "FEW_CHAT2AGENT_CONVERSATION",
    )
    if any(name in os.environ for name in bridge_variables) or not (
        sys.stdin.isatty() and sys.stderr.isatty()
    ):
        raise setup.SetupError(
            "Uninstall requires the human's terminal, outside the bridge."
        )


def safe_path(path):
    if not path.is_absolute() or ".." in path.parts or path.is_symlink():
        raise setup.SetupError(f"Unsafe component path: {path}")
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
            raise setup.SetupError(f"Unsafe component directory: {parent}")


def owned_file(path):
    safe_path(path)
    content, info = setup.read_regular(path, str(path))
    if info is not None and (
        info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o022
    ):
        raise setup.SetupError(f"Unsafe ownership or links: {path}")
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


def hook_preflight(path):
    original, info = owned_file(path)
    if original is None:
        return None, None, None
    block = setup.hook_content(b"")
    if setup.BEGIN not in original and setup.END not in original:
        return original, info, original
    if (
        original.count(setup.BEGIN) != 1
        or original.count(setup.END) != 1
        or original.count(block) != 1
    ):
        raise setup.SetupError(
            "Refusing malformed or customized reminder block in .bashrc"
        )
    offset = original.index(block)
    if offset and original[offset - 1 : offset] != b"\n":
        raise setup.SetupError("Refusing ambiguous reminder block in .bashrc")
    if info.st_gid not in {os.getegid(), *os.getgroups()}:
        raise setup.SetupError("Cannot preserve .bashrc group ownership")
    if not os.access(path.parent, os.W_OK | os.X_OK):
        raise setup.SetupError("Cannot replace .bashrc in its directory")
    return original, info, original.replace(block, b"", 1)


def manager(*args, missing_ok=False):
    result = subprocess.run(
        ["systemctl", "--user", *args], capture_output=True, text=True, timeout=30
    )
    # Some managers return nonzero for a missing unit while supplying its properties.
    # The caller must still verify the complete not-found state.
    if result.returncode and not (
        missing_ok and result.returncode == 1 and result.stdout
    ):
        raise setup.SetupError(
            f"systemctl {' '.join(args)} failed (exit {result.returncode}): "
            f"{result.stderr.strip()}"
        )
    return result.stdout


def check_enablement(path, state):
    """Allow only the link created by enabling the rendered unit."""
    expected = path.parent / "default.target.wants" / SERVICE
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
                    raise setup.SetupError("Unsafe systemd dependency directory")
                if name == SERVICE or entry.resolve() == path:
                    if (
                        entry != expected
                        or entry.resolve() != path
                        or entry.lstat().st_uid != os.getuid()
                    ):
                        raise setup.SetupError("Unexpected service enablement link")
                    found = True
            elif entry != path and name == SERVICE:
                raise setup.SetupError("Unexpected service file or dependency")
    if found != (state == "enabled"):
        raise setup.SetupError("Cannot verify service enablement links")


def unit_preflight(path, home):
    original, info = owned_file(path)
    pending = path.with_name(f".{path.name}.reload-pending")
    if os.path.lexists(pending):
        raise setup.SetupError(
            "Pending service reload; resolve it before uninstalling."
        )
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
        "Job",
        *dependencies,
    )
    output = manager(
        "show",
        "--all",
        *(f"--property={field}" for field in fields),
        SERVICE,
        missing_ok=original is None,
    )
    pairs = [line.split("=", 1) for line in output.splitlines()]
    if any(len(pair) != 2 for pair in pairs) or len(pairs) != len(fields):
        raise setup.SetupError("Cannot verify systemd unit identity")
    state = dict(pairs)
    if set(state) != set(fields):
        raise setup.SetupError("Cannot verify systemd unit identity")
    if state["Job"] not in ("", "0"):
        raise setup.SetupError("A systemd job is pending for the service")
    if any(state[field] for field in dependencies):
        raise setup.SetupError("Unverified systemd stop dependencies or triggers")
    if original is None:
        if (
            state["FragmentPath"]
            or state["LoadState"] != "not-found"
            or state["DropInPaths"]
            or state["ActiveState"] != "inactive"
            or state["UnitFileState"]
            or state["Names"] not in ("", SERVICE)
            or state["NeedDaemonReload"] != "no"
        ):
            raise setup.SetupError("Unexpected systemd unit without managed file")
        if path.parent.exists():
            check_enablement(path, "disabled")
        return None, None, state
    if (
        original
        not in {
            os.fsencode(setup.render_unit(home)),
            os.fsencode(setup.render_unit(home, recommended_shell=True)),
        }
        or state["FragmentPath"] != str(path)
        or state["LoadState"] != "loaded"
        or state["DropInPaths"]
        or state["Names"] != SERVICE
        or state["NeedDaemonReload"] != "no"
        or state["UnitFileState"] not in ("enabled", "disabled")
        or state["ActiveState"] not in ("active", "inactive", "failed")
    ):
        raise setup.SetupError("Refusing unverified or customized systemd unit")
    if not os.access(path.parent, os.W_OK | os.X_OK):
        raise setup.SetupError("Cannot remove the managed unit from its directory")
    check_enablement(path, state["UnitFileState"])
    return original, info, state


def verify_unit_unchanged(path, original, info):
    current, current_info = owned_file(path)
    if (
        current != original
        or current_info is None
        or file_identity(current_info) != file_identity(info)
    ):
        raise setup.SetupError("Managed unit changed during uninstall")


def confirm_uninstall(data):
    print("Uninstall removes the managed reminder and service.", file=sys.stderr)
    print("The bridge may disconnect.", file=sys.stderr)
    try:
        if data is not None:
            print(f"PURGE permanently deletes all contents of: {data}", file=sys.stderr)
            print("Stop all work and maintenance before continuing.", file=sys.stderr)
            return input("Type PURGE to continue: ").strip() == "PURGE"
        return input("Proceed with uninstall? [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def main(*, purge=False):
    human_terminal()
    if not os.environ.get("HOME"):
        raise setup.SetupError("Uninstall requires HOME to be set")
    home = Path(os.environ["HOME"])
    if os.getuid() != os.geteuid() or home != Path(pwd.getpwuid(os.getuid()).pw_dir):
        raise setup.SetupError("Cannot verify the worker account HOME for uninstall")
    path = home / ".bashrc"
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    unit = config / "systemd/user" / SERVICE
    original, _, desired = hook_preflight(path)
    service, _, _ = unit_preflight(unit, home)
    data = setup.bundle_root() / "data" if purge else None
    if original == desired and service is None and data is None:
        print("No managed components installed.")
        return 0
    if not confirm_uninstall(data):
        print("Uninstall cancelled.")
        return 0
    with ExitStack() as held:
        home_fd = held.enter_context(setup.locked_directory(home, nonblocking=True))
        unit_fd = (
            held.enter_context(setup.locked_directory(unit.parent, nonblocking=True))
            if service is not None
            else None
        )
        original, info, desired = hook_preflight(path)
        service, service_info, state = unit_preflight(unit, home)
        if service is not None and unit_fd is None:
            raise setup.SetupError("Service appeared during preflight; retry uninstall")
        purge_contents = (
            held.enter_context(prepared_purge(data)) if data is not None else None
        )
        completed = []
        try:
            if service is not None and unit_fd is not None:
                if state["ActiveState"] != "inactive":
                    manager("stop", SERVICE)
                    completed.append("service stopped")
                    print("Managed service stopped.", flush=True)
                # Successful synchronous manager operations establish completion.
                # Do not require fresh cached unit properties after our mutations.
                verify_unit_unchanged(unit, service, service_info)
                if state["UnitFileState"] == "enabled":
                    manager("disable", "--no-reload", SERVICE)
                    completed.append("service disabled")
                    print("Managed service disabled.", flush=True)
                verify_unit_unchanged(unit, service, service_info)
                check_enablement(unit, "disabled")
                unit.unlink()
                completed.append("unit removed")
                print("Managed unit removed; user manager reload pending.", flush=True)
                os.fsync(unit_fd)
                manager("daemon-reload")
                completed.append("user manager reloaded")
                print("User manager reloaded.", flush=True)
                if os.path.lexists(unit):
                    raise setup.SetupError("Managed unit appeared after reload")
            if original != desired:
                current, current_info, _ = hook_preflight(path)
                if (
                    current != original
                    or current_info is None
                    or file_identity(current_info) != file_identity(info)
                ):
                    raise setup.SetupError("Reminder changed during uninstall")
                setup.atomic_write(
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
        ) as error:
            raise setup.SetupError(
                f"Uninstall incomplete; completed: {', '.join(completed) or 'none confirmed'}. {error}"
            ) from error
    print("Managed bootstrap components removed.")
    return 0
