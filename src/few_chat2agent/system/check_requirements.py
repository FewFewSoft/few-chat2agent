"""Read-only checks for the bootstrap runtime profiles."""

import os
import shutil
import subprocess
import sys
from pathlib import Path


def manager_reachable():
    try:
        return (
            subprocess.run(
                ["systemctl", "--user", "show-environment"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode
            == 0
        )
    except OSError:
        return False


def main(profile, *, toolchain_ok=True):
    tty = sys.stdout.isatty()
    failures = 0
    total = 0
    additional_total = additional_failures = 0

    def report(ok, label, success, failure, *, additional=False):
        nonlocal failures, total, additional_total, additional_failures
        total += 1
        failures += not ok
        if additional:
            additional_total += 1
            additional_failures += not ok
        mark, status = ("✅", "OK") if ok else ("❌", "KO")
        status = f"{mark} {status:<4}"
        if tty:
            color = "32" if ok else "31"
            status = f"\033[{color}m{status}\033[0m"
        print(f"{status} {label}: {success if ok else failure}")

    print(f"Requirements profile: {profile}")
    if profile == "all":
        print(
            "Common and one-shot requirements; hook/persistent-only checks follow where labelled."
        )
    report(
        sys.version_info >= (3, 11),
        "python3",
        "available",
        "Python 3.11 or newer is required",
    )
    commands = ["bash", "dirname", "uv"]
    if profile in ("service", "all"):
        commands += ["node", "npm", "systemctl"]
    if profile in ("tools", "all"):
        commands += ["git", "codex"]
    for name in commands:
        available = shutil.which(name) is not None
        if name == "uv" and not available:
            available = any(
                path.is_file() and os.access(path, os.X_OK)
                for path in (
                    Path.home() / ".local/bin/uv",
                    Path.home() / ".cargo/bin/uv",
                )
            )
        report(
            available,
            name
            + (
                " (persistent only)" if profile == "all" and name == "systemctl" else ""
            ),
            "available",
            "missing from PATH; provide it before setup",
            additional=name == "systemctl",
        )
    if profile in ("service", "all"):
        from few_chat2agent.integrations.desktop_commander.env import tool_directory

        try:
            directory = tool_directory()
        except ValueError as error:
            report(False, "uv tool", "", str(error))
        else:
            report(True, "uv tool", str(directory), "")
    if profile == "tools" and not toolchain_ok:
        report(
            False, "Codex toolchain", "", "could not prepare the existing environment"
        )
    if profile in ("service", "all") and not toolchain_ok:
        report(
            False, "NVM default", "", "could not activate the default Node.js version"
        )

    if profile in ("hook", "tools", "all"):
        proc = Path("/proc/self")
        readable = all(
            os.access(proc / name, os.R_OK)
            for name in ("comm", "status", "stat", "cmdline")
        )
        readable = (
            readable
            and (proc / "exe").exists()
            and os.access("/proc/sys/kernel/random/boot_id", os.R_OK)
            and (proc / "fd").is_dir()
        )
        report(
            readable,
            "/proc",
            "Linux process and boot information readable",
            "readable Linux procfs required",
        )

    if profile in ("hook", "service", "all"):
        paths = ["/usr/bin/bash"]
        for path in paths:
            report(
                Path(path).is_file() and os.access(path, os.X_OK),
                path + (" (hook/persistent only)" if profile == "all" else ""),
                "executable",
                "required by generated hook or unit",
                additional=True,
            )
    if profile in ("service", "all"):
        report(
            manager_reachable(),
            "systemctl --user (persistent only)",
            "user manager reachable",
            "user manager unavailable",
            additional=True,
        )
    if profile == "all":
        one_shot_total = total - additional_total
        one_shot_failures = failures - additional_failures
        print(
            f"One-shot: {one_shot_total - one_shot_failures} OK, {one_shot_failures} KO"
        )
        print(
            f"Hook/persistent-only: {additional_total - additional_failures} OK, {additional_failures} KO"
        )
    print(f"Summary: {total - failures} OK, {failures} KO")
    return int(bool(failures))
