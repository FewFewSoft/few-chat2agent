"""Preview or explicitly install the managed hook and user unit."""

import fcntl
import os
import shlex
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from few_chat2agent.system import runtime_context
from few_chat2agent.system.bundle import bundle_root, public_command

CONVENTION = bundle_root() / "convention"
BEGIN = b"# BEGIN few-chat2agent reminder"
END = b"# END few-chat2agent reminder"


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


def setup_error(message):
    print(setup_color(message, "91", stream=sys.stderr), file=sys.stderr)


def service_state(query):
    try:
        result = subprocess.run(
            ["systemctl", "--user", query, "desktop-commander.service"],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None
    state = result.stdout.strip()
    if query == "is-active":
        if (result.returncode, state) in (
            (0, "active"),
            (3, "inactive"),
            (3, "failed"),
        ):
            return state
    elif (result.returncode, state) in (
        (0, "enabled"),
        (0, "enabled-runtime"),
        (1, "disabled"),
    ):
        return state
    return None


def show_service_actions(actions):
    for message, _ in actions:
        print(message)
    print()
    for _, verb in actions:
        print(setup_color(f"systemctl --user {verb} desktop-commander.service", "93"))


def setup_next_steps(mode):
    service = mode in ("--install-service", "--install-all")
    setup_success("Setup complete.")
    if (
        mode in ("--install-hook", "--install-all")
        and sys.stdin.isatty()
        and sys.stderr.isatty()
    ):
        from few_chat2agent.system.remote_control import show_reminder

        sys.stdout.flush()
        try:
            show_reminder()
        except (OSError, ValueError) as error:
            print(
                f"Reminder unavailable: {error}. Run few-chat2agent remote-control --show.",
                file=sys.stderr,
            )
    if not service:
        return
    active = service_state("is-active")
    enabled = service_state("is-enabled")
    print()
    print(setup_color("ACTION REQUIRED", "93"))
    if service:
        actions = []
        if enabled in ("disabled", "enabled-runtime"):
            actions.append(("Enable automatic service startup.", "enable"))
        elif enabled != "enabled":
            show_service_actions(
                [("If persistent startup is not enabled, enable it:", "enable")]
            )
            print()
        if active in ("inactive", "failed"):
            actions.append(("Start Desktop Commander.", "start"))
        elif active == "active":
            actions.append(
                ("Restart Desktop Commander (disconnects the bridge).", "restart")
            )
        else:
            if actions:
                show_service_actions(actions)
                print()
                actions = []
            show_service_actions(
                [("Start Desktop Commander if it is not running:", "start")]
            )
            print()
            actions.append(
                (
                    "If already running, restart manually (disconnects the bridge):",
                    "restart",
                )
            )
        if actions:
            show_service_actions(actions)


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


def render_unit(home, *, recommended_shell=False):
    runner = unit_quote(public_command()[0]).replace("$", "$$")
    return (
        "# few-chat2agent managed unit v2\n"
        "[Unit]\nDescription=Desktop Commander Remote\n"
        "After=network-online.target\nWants=network-online.target\n"
        "StartLimitIntervalSec=5min\nStartLimitBurst=5\n\n"
        "[Service]\nType=exec\nStandardInput=null\nTimeoutStartSec=420\n"
        f'Environment="HOME={unit_quote(str(home))}"\n'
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


@contextmanager
def locked_directory(path, *, nonblocking=False):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
        yield fd
    finally:
        os.close(fd)


def atomic_write(path, data, directory, mode=0o600, *, times=None, group=None):
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            if group is not None:
                os.fchown(stream.fileno(), -1, group)
            os.fchmod(stream.fileno(), mode)
            if times is not None:
                os.utime(stream.fileno(), ns=times)
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.fsync(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def hook_content(original):
    reminder = os.fsencode(shlex.quote(public_command()[0]))
    interpreter = os.fsencode(shlex.quote(sys.executable))
    bundle = os.fsencode(shlex.quote(str(CONVENTION.parent)))
    block = (
        BEGIN
        + b"\ncase $- in *i*) if command -v python3 >/dev/null 2>&1; then\n"
        + b"  if [[ -x "
        + reminder
        + b" && -x "
        + interpreter
        + b" ]]; then "
        + reminder
        + b" remote-control --auto;\n"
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


def install_hook(home):
    path = home / ".bashrc"
    with locked_directory(home) as directory:
        original, info = read_regular(path, ".bashrc")
        desired = hook_content(original or b"")
        if original == desired:
            setup_success("Reminder hook up to date.")
        else:
            mode = stat.S_IMODE(info.st_mode) if info else 0o600
            atomic_write(path, desired, directory, mode)
            setup_success("Reminder hook installed in ~/.bashrc.")


def install_service(path, desired):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f".{path.name}.reload-pending")
    with locked_directory(path.parent) as directory:
        original, info = read_regular(path, "service file")
        waiting, _ = read_regular(pending, "reload marker")
        if original != desired:
            if info is not None:
                backup = path.with_suffix(".service.backup")
                atomic_write(
                    backup,
                    original,
                    directory,
                    stat.S_IMODE(info.st_mode),
                    times=(info.st_atime_ns, info.st_mtime_ns),
                )
            # Record the work before publishing the unit. A crash before reload
            # may cause an extra reload, but cannot silently skip the needed one.
            atomic_write(pending, b"", directory)
            atomic_write(path, desired, directory)
        elif waiting is None:
            setup_success("Service desktop-commander up to date.")

        if original != desired or waiting is not None:
            result = subprocess.run(["systemctl", "--user", "daemon-reload"]).returncode
            if result:
                setup_error("Service unit written; daemon-reload failed.")
                print(
                    setup_color(
                        "ACTION REQUIRED: few-chat2agent setup --install-service",
                        "93",
                        stream=sys.stderr,
                    ),
                    file=sys.stderr,
                )
                return 128 - result if result < 0 else result
            pending.unlink()
            os.fsync(directory)
            setup_success("Service unit installed/updated; daemon reloaded.")
    return 0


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


def main(mode):
    if not os.environ.get("HOME"):
        raise SetupError("Setup requires HOME to be set.")
    from few_chat2agent.config import handoff_config

    for line in handoff_config.model_lines(handoff_config.load()):
        print(line)
    home = Path(os.environ["HOME"])
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    unit = config / "systemd/user/desktop-commander.service"
    profiles = (
        ("hook", "service")
        if mode == "--install-all"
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
    if mode == "--preview":
        print(render_unit(home), end="")
        print(f"\nTarget: {unit}\nRun setup or an individual install flag to apply.")
        print(
            "Desktop Commander shell preference is confirmed during interactive service setup."
        )
    elif result == 0:
        try:
            runtime_context.commission_setup(confirm_runtime_ownership)
        except (OSError, ValueError) as error:
            raise SetupError(f"Runtime storage: {error}", 2) from error
        if mode in ("--install-hook", "--install-all"):
            try:
                install_hook(home)
            except (OSError, SetupError):
                if mode == "--install-all":
                    setup_error(
                        "Setup stopped during reminder installation; service step pending."
                    )
                raise
        if mode in ("--install-service", "--install-all"):
            try:
                from few_chat2agent.integrations.desktop_commander.shell_config import (
                    configure_default_shell,
                )

                recommended_shell = configure_default_shell(home, unit)
                result = install_service(
                    unit,
                    os.fsencode(render_unit(home, recommended_shell=recommended_shell)),
                )
            except (OSError, SetupError):
                if mode == "--install-all":
                    setup_error(
                        "Partial setup: reminder hook completed; service installation failed."
                    )
                raise
            if result and mode == "--install-all":
                setup_error(
                    "Partial setup: reminder hook completed; service installation failed."
                )
        if result == 0:
            setup_next_steps(mode)
    return result
