"""Run one historical test in a disposable Linux namespace.

Usage: python3 -I -B tests/isolated_tests.py test_tasks.TaskTests.test_name
No host home, Git metadata, process namespace, network or coordination state is mounted.
"""

import ast
import os
import pwd
import runpy
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
NAMESPACES = ("mnt", "pid", "net", "ipc", "uts", "user")
STANDALONE = ("private_runtime", "test_model_catalog")


def verify_namespace():
    """Verify mount and namespace boundaries without inspecting host resources."""
    mountinfo = Path("/proc/self/mountinfo").read_text().splitlines()
    mounts = {
        fields[4]: (fields[5].split(","), fields[fields.index("-") + 1])
        for line in mountinfo
        if (fields := line.split())
    }
    allowed = {
        "/",
        "/usr",
        "/lib",
        "/lib64",
        "/source",
        "/tmp",
        "/proc",
        "/dev",
        "/dev/pts",
        "/dev/shm",
        "/dev/null",
        "/dev/zero",
        "/dev/full",
        "/dev/random",
        "/dev/urandom",
        "/dev/tty",
        "/source/.venv",
    }
    expected = {
        "/": "tmpfs",
        "/tmp": "tmpfs",
        "/proc": "proc",
        "/dev": "tmpfs",
        "/dev/pts": "devpts",
        "/dev/shm": "tmpfs",
    }
    if (
        PROJECT != Path("/source")
        or set(mounts) - allowed
        or any(
            "ro" not in mounts.get(path, ([], ""))[0]
            for path in ("/usr", "/lib", "/lib64")
        )
        or any(mounts.get(path, ([], ""))[1] != kind for path, kind in expected.items())
        or "ro" not in mounts.get("/source", ([], ""))[0]
        or "ro" not in mounts.get("/source/.venv", ([], ""))[0]
        or not any(line.split()[3:5] == ["/", "/"] for line in mountinfo)
        or pwd.getpwuid(os.getuid()).pw_dir != "/tmp/home"
        or os.path.lexists("/usr/bin/codex")
        or os.path.lexists("/bin/codex")
        or set(os.listdir("/"))
        - {"source", "usr", "lib", "lib64", "bin", "proc", "dev", "tmp", "etc"}
        or any(
            not os.environ.get("FIXTURE_HOST_" + name.upper())
            or os.readlink("/proc/self/ns/" + name)
            == os.environ["FIXTURE_HOST_" + name.upper()]
            for name in NAMESPACES
        )
    ):
        raise unittest.SkipTest("Private Linux namespaces have not been verified")


def require_isolation():
    """Fail closed before any fixture setup or sensitive operation."""
    verify_namespace()
    if (
        Path.cwd() != PROJECT
        or os.listdir("/dev/pts") != ["ptmx"]
        or os.environ.get("HOME") != "/tmp/home"
        or os.environ.get("CODEX_HOME") != "/tmp/codex"
        or os.environ.get("TMPDIR") != "/tmp"
    ):
        raise unittest.SkipTest("Private test environment has not been verified")


def selected_tests(selector):
    # Discover from source without importing application modules on the host.
    if selector in STANDALONE:
        return [selector]
    parts = selector.split(".")
    if not 1 <= len(parts) <= 3 or not all(part.isidentifier() for part in parts):
        raise SystemExit("Specify test_module[.TestClass[.test_method]]")
    path = PROJECT / "tests/integration" / (parts[0] + ".py")
    if not path.is_file() or not parts[0].startswith("test_"):
        raise SystemExit("Unknown test module")
    matches = []
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.ClassDef):
            for method in node.body:
                if isinstance(method, ast.FunctionDef) and method.name.startswith(
                    "test_"
                ):
                    names = [parts[0], node.name, method.name]
                    if names[: len(parts)] == parts:
                        matches.append(".".join(names))
    if not matches:
        raise SystemExit("No matching tests")
    return matches


def main():
    if len(sys.argv) < 2:
        raise SystemExit("Specify test_module[.TestClass[.test_method]]")
    if not (sys.flags.isolated and sys.dont_write_bytecode):
        raise SystemExit("Use python3 -I -B")
    if PROJECT == Path("/source"):
        if len(sys.argv) != 2 or (
            sys.argv[1] not in STANDALONE and sys.argv[1].count(".") != 2
        ):
            raise SystemExit(
                "Expected one test method or standalone suite inside the namespace"
            )
        require_isolation()
        for directory in ("/tmp/home", "/tmp/codex"):
            Path(directory).mkdir(mode=0o700)
        os.umask(0o077)
        # Commission only the synthetic account inside the verified namespace.
        from few_chat2agent.system.runtime_storage import BINDING, UNCLAIMED

        (Path("/tmp/home") / BINDING).write_bytes(UNCLAIMED)
        sys.path.insert(0, str(PROJECT / "tests"))
        sys.path.insert(0, str(PROJECT / "tests/integration"))
        if sys.argv[1] in STANDALONE:
            script = PROJECT / "tests/integration" / (sys.argv[1] + ".py")
            sys.argv = [str(script)]
            runpy.run_path(str(script), run_name="__main__")
        else:
            unittest.main(module=None, argv=[sys.argv[0], "-v", sys.argv[1]])
        return
    if Path.cwd() != PROJECT or PROJECT.is_symlink():
        raise SystemExit("Run from the canonical project root")
    # The source bind must not include shared Git metadata or external links.
    if any(
        os.path.lexists(directory / ".git") for directory in (PROJECT, *PROJECT.parents)
    ) or any(path.is_symlink() or path.name == ".git" for path in PROJECT.rglob("*")):
        raise SystemExit(
            "Expected a standalone source copy without Git metadata or symlinks"
        )
    prepared = Path(os.environ.get("FEW_CHAT2AGENT_TEST_ENV", "")).resolve(strict=True)
    if not (prepared / "bin/few-chat2agent").is_file():
        raise SystemExit("Provide a prepared relocatable editable test environment")
    command = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--tmpfs",
        "/",
        "--ro-bind",
        "/usr",
        "/usr",
        "--ro-bind",
        "/lib",
        "/lib",
        "--ro-bind",
        "/lib64",
        "/lib64",
        "--symlink",
        "usr/bin",
        "/bin",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/dev/shm",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        str(PROJECT),
        "/source",
        "--ro-bind",
        str(prepared),
        "/source/.venv",
        "--chdir",
        "/source",
        "--clearenv",
        "--setenv",
        "PATH",
        "/source/tools:/usr/bin:/bin",
        "--setenv",
        "HOME",
        "/tmp/home",
        "--setenv",
        "CODEX_HOME",
        "/tmp/codex",
        "--setenv",
        "TMPDIR",
        "/tmp",
        "--setenv",
        "GIT_CONFIG_NOSYSTEM",
        "1",
        "--setenv",
        "GIT_CONFIG_GLOBAL",
        "/dev/null",
        "--setenv",
        "GIT_TERMINAL_PROMPT",
        "0",
        "--setenv",
        "GIT_ALLOW_PROTOCOL",
        "file",
    ]
    for name in NAMESPACES:
        command.extend(
            (
                "--setenv",
                "FIXTURE_HOST_" + name.upper(),
                os.readlink("/proc/self/ns/" + name),
            )
        )
    command.extend(
        ("/source/.venv/bin/python", "-I", "-B", "/source/tests/isolated_tests.py")
    )
    names = list(
        dict.fromkeys(
            name for selector in sys.argv[1:] for name in selected_tests(selector)
        )
    )
    failed = 0
    for name in names:
        print(name, flush=True)
        try:
            # Provide a synthetic account lookup independent of fixture HOME overrides.
            read_fd, write_fd = os.pipe()
            try:
                account = f"fixture:x:{os.getuid()}:{os.getgid()}:Fixture:/tmp/home:/bin/bash\n"
                os.write(write_fd, account.encode())
            finally:
                os.close(write_fd)
            try:
                result = subprocess.run(
                    [
                        *command[:-4],
                        "--dir",
                        "/etc",
                        "--file",
                        str(read_fd),
                        "/etc/passwd",
                        *command[-4:],
                        name,
                    ],
                    pass_fds=(read_fd,),
                    env={"PATH": "/usr/bin:/bin"},
                    stdin=subprocess.DEVNULL,
                    timeout=90,
                )
            finally:
                os.close(read_fd)
        except subprocess.TimeoutExpired:
            print("Fixture timed out", file=sys.stderr)
            failed += 1
        else:
            failed += result.returncode != 0
    raise SystemExit(bool(failed))


if __name__ == "__main__":
    main()
