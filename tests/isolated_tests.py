"""Run integration tests in disposable Linux namespaces.

Usage: python3 -I -B tests/isolated_tests.py test_scheduler.SchedulerTests.test_graph
No host home, Git metadata, process namespace, network or coordination state is mounted.
"""

import ast
import json
import os
import pwd
import runpy
import shutil
import stat
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
NAMESPACES = ("mnt", "pid", "net", "ipc", "uts", "user")
STANDALONE = ("private_runtime", "test_model_catalog")
CONTROL = ("test_scheduler", "test_service")
RUN = Path("/run")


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
    if "FIXTURE_RUN" in os.environ:
        allowed.update(("/run", "/source/tests/runs"))
        if (
            "rw" not in mounts.get("/run", ([], ""))[0]
            or "ro" not in mounts.get("/source/tests/runs", ([], ""))[0]
            or mounts.get("/source/tests/runs", ([], ""))[1] != "tmpfs"
            or str(RUN.stat().st_ino) != os.environ["FIXTURE_RUN"]
            or RUN.stat().st_uid != os.getuid()
            or RUN.stat().st_mode & 0o777 != 0o700
        ):
            raise unittest.SkipTest("Private run mount has not been verified")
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
        or pwd.getpwuid(os.getuid()).pw_dir != os.environ.get("HOME")
        or os.path.lexists("/usr/bin/codex")
        or os.path.lexists("/bin/codex")
        or set(os.listdir("/"))
        - {"source", "usr", "lib", "lib64", "bin", "proc", "dev", "tmp", "etc", "run"}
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
    base = RUN if "FIXTURE_CONTROL" in os.environ else Path("/tmp")
    if (
        Path.cwd() != PROJECT
        or os.listdir("/dev/pts") != ["ptmx"]
        or os.environ.get("HOME") != str(base / "home")
        or os.environ.get("CODEX_HOME") != str(base / "codex")
        or os.environ.get("TMPDIR") != str(base)
    ):
        raise unittest.SkipTest("Private test environment has not been verified")


def control_root():
    require_isolation()
    if "FIXTURE_CONTROL" not in os.environ or os.getppid() != 1:
        raise unittest.SkipTest("Expected a supervised control-plane fixture")
    root = RUN / "fixture"
    root.mkdir(mode=0o700)
    return root


def verify_termination(test_pid, completion):
    """PID 1 adopts even detached orphans. Only ECHILD proves quiescence."""
    _, status = os.waitpid(test_pid, 0)
    deadline = time.monotonic() + 2
    while True:
        try:
            pid, child_status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return status == 0 and os.read(completion, 1) == b"1"
        if not pid:
            if time.monotonic() < deadline:
                time.sleep(0.02)
                continue
            # Exiting namespace init makes Linux kill every remaining member.
            print("Live fixture descendants at shutdown", file=sys.stderr)
            return False
        print(f"Reaped fixture PID {pid} status {child_status}", file=sys.stderr)


def supervise(name):
    require_isolation()
    if os.getpid() != 1 or "FIXTURE_RUN" not in os.environ:
        raise SystemExit("Expected private namespace init")
    # The standalone audit hooks forbid filesystem writes outside their
    # fixtures. Only the supervisor publishes filesystem markers.
    reader, writer = os.pipe()
    pid = os.fork()
    if pid:
        os.close(writer)
        print(f"Fixture test PID {pid}", file=sys.stderr, flush=True)
        try:
            if not verify_termination(pid, reader):
                raise SystemExit(1)
        finally:
            os.close(reader)
        (RUN / "quiescent").touch(exist_ok=False)
        return
    os.close(reader)
    if name in STANDALONE:
        script = PROJECT / "tests/integration" / (name + ".py")
        sys.argv = [str(script)]
        try:
            runpy.run_path(str(script), run_name="__main__")
        except SystemExit as error:
            if error.code:
                raise
    else:
        result = unittest.main(
            module=None, argv=[sys.argv[0], "-v", name], exit=False
        ).result
        if not result.wasSuccessful() or result.testsRun != 1 or result.skipped:
            raise SystemExit(1)
    os.write(writer, b"1")
    os.close(writer)


def create_run():
    if (PROJECT / "tests").is_symlink():
        raise SystemExit("Unsafe tests directory")
    parent = PROJECT / "tests/runs"
    parent.mkdir(mode=0o700, exist_ok=True)
    if (
        parent.is_symlink()
        or parent.stat().st_uid != os.getuid()
        or parent.stat().st_mode & 0o077
    ):
        raise SystemExit("Expected private tests/runs directory")
    run = parent / uuid.uuid4().hex
    run.mkdir(mode=0o700)
    return run


def finish_run(run, success):
    marker = run / "quiescent"
    if success and not marker.is_symlink() and marker.is_file():
        shutil.rmtree(run)
        return True
    print(f"Preserved fixture artifacts in {run}", file=sys.stderr)
    return False


def selected_tests(selector, source=PROJECT):
    # Discover from source without importing application modules on the host.
    if selector in STANDALONE:
        return [selector]
    parts = selector.split(".")
    if not 1 <= len(parts) <= 3 or not all(part.isidentifier() for part in parts):
        raise SystemExit("Specify test_module[.TestClass[.test_method]]")
    path = source / "tests/integration" / (parts[0] + ".py")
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


def snapshot(source, destination):
    """Copy only public inputs, without traversing private or generated trees."""
    roots = (
        "src",
        "tests",
        "convention",
        "conf.samples",
        "specs",
        "pyproject.toml",
        "uv.lock",
        "LICENSE",
        "README.md",
        "AGENTS.md",
    )
    excluded = {
        ".venv",
        "__pycache__",
        ".ruff_cache",
        ".uv-cache",
        ".pytest_cache",
        ".cache",
        "conf",
        "data",
        "runs",
    }

    def copy(path):
        target = destination / path.relative_to(source)
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            target.mkdir()
            for item in path.iterdir():
                if item.name == ".git":
                    raise SystemExit("Unexpected Git metadata in source")
                if item.name not in excluded and not item.name.endswith(
                    (".pyc", ".egg-info")
                ):
                    copy(item)
        elif stat.S_ISREG(mode):
            shutil.copyfile(path, target)
            target.chmod(mode & 0o777)
        else:
            raise SystemExit(f"Unexpected link or special file: {path}")

    destination.mkdir()
    for name in roots:
        copy(source / name)
    (destination / "tests/runs").mkdir()
    (destination / ".venv").mkdir()


def prepare(run):
    source = run / "source"
    snapshot(PROJECT, source)
    prepared = run / "environment"
    home = run / "home"
    home.mkdir()
    uv = shutil.which("uv")
    if not uv or not Path(uv).is_absolute():
        raise SystemExit("uv is required for test preparation")
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(run),
        "UV_CACHE_DIR": str(run / "cache"),
        "UV_PROJECT_ENVIRONMENT": str(prepared),
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_LINK_MODE": "copy",
        "UV_NO_CONFIG": "1",
        "UV_NO_PROGRESS": "1",
        "UV_VENV_RELOCATABLE": "1",
    }
    for args in (
        ["venv", "--relocatable", "--python", "/usr/bin/python3", str(prepared)],
        ["sync", "--locked", "--no-dev", "--python", "/usr/bin/python3"],
    ):
        subprocess.run(
            [uv, *args],
            cwd=source,
            env=env,
            check=True,
            timeout=120,
            stdin=subprocess.DEVNULL,
        )
    if not os.access(prepared / "bin/few-chat2agent", os.X_OK):
        raise SystemExit("Missing prepared CLI")
    # uv records the build location in editable metadata. Only /source is
    # available to the isolated interpreter and synthetic bundle copies.
    (site,) = (prepared / "lib").glob("python*/site-packages")
    (link,) = [
        file
        for file in site.glob("*.pth")
        if file.read_text().strip() == str(source / "src")
    ]
    (metadata,) = site.glob("few_chat2agent-*.dist-info/direct_url.json")
    origin = json.loads(metadata.read_text())
    if origin != {"url": source.as_uri(), "dir_info": {"editable": True}}:
        raise SystemExit("Unexpected editable installation")
    link.write_text("/source/src\n")
    origin["url"] = "file:///source"
    metadata.write_text(json.dumps(origin))
    return source, prepared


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
        if os.getpid() != 1 or "FIXTURE_RUN" not in os.environ:
            raise SystemExit("Expected private namespace init")
        # Only the verified private tmpfs contains this synthetic machine ID.
        Path("/etc/machine-id").write_text("0123456789abcdef0123456789abcdef\n")
        base = RUN if "FIXTURE_CONTROL" in os.environ else Path("/tmp")
        for directory in (base / "home", base / "codex"):
            Path(directory).mkdir(mode=0o700)
        os.umask(0o077)
        # Commission only the synthetic account inside the verified namespace.
        from few_chat2agent.shared.runtime_storage import BINDING, UNCLAIMED

        (base / "home" / BINDING).write_bytes(UNCLAIMED)
        sys.path.insert(0, str(PROJECT / "tests"))
        sys.path.insert(0, str(PROJECT / "tests/integration"))
        supervise(sys.argv[1])
        return
    if Path.cwd() != PROJECT or PROJECT.is_symlink():
        raise SystemExit("Run from the canonical project root")
    if any(
        os.path.lexists(directory / ".git") for directory in (PROJECT, *PROJECT.parents)
    ):
        raise SystemExit("Expected a standalone source copy without Git metadata")
    run = create_run()
    print(f"Fixture artifacts in {run}", flush=True)
    source, prepared = prepare(run)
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
        str(source),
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
            name
            for selector in sys.argv[1:]
            for name in selected_tests(selector, source)
        )
    )
    failed = 0
    for index, name in enumerate(names):
        print(name, flush=True)
        fixture = run / str(index)
        fixture.mkdir(mode=0o700)
        options = [
            "--as-pid-1",
            "--tmpfs",
            "/source/tests/runs",
            "--remount-ro",
            "/source/tests/runs",
            "--bind",
            str(fixture),
            "/run",
            "--setenv",
            "FIXTURE_RUN",
            str(fixture.stat().st_ino),
        ]
        home = "/tmp/home"
        if name.split(".")[0] in CONTROL:
            home = "/run/home"
            options.extend(
                [
                    "--setenv",
                    "FIXTURE_CONTROL",
                    "1",
                    "--setenv",
                    "HOME",
                    home,
                    "--setenv",
                    "CODEX_HOME",
                    "/run/codex",
                    "--setenv",
                    "TMPDIR",
                    "/run",
                ]
            )
        try:
            # Provide a synthetic account lookup independent of fixture HOME overrides.
            read_fd, write_fd = os.pipe()
            try:
                account = (
                    f"fixture:x:{os.getuid()}:{os.getgid()}:Fixture:{home}:/bin/bash\n"
                )
                os.write(write_fd, account.encode())
            finally:
                os.close(write_fd)
            try:
                result = subprocess.run(
                    [
                        *command[:-4],
                        *options,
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
            break
        else:
            success = result.returncode == 0
            marker = fixture / "quiescent"
            success = success and not marker.is_symlink() and marker.is_file()
            failed += not success
            if not success:
                break
    if not failed:
        (run / "quiescent").touch(exist_ok=False)
    finish_run(run, not failed)
    raise SystemExit(bool(failed))


if __name__ == "__main__":
    main()
