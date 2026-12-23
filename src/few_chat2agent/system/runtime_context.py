"""One immutable dependency selection per interpreter, before service imports."""

import os
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from few_chat2agent.system.bundle import bundle_root


@dataclass(frozen=True)
class PrivateRuntime:
    root: Path
    run: Callable
    notify: Callable
    identity: Callable

    def check(self):
        for path in (
            self.root,
            *(
                self.root / name
                for name in ("home", "codex", "tmp", "conf", "projects")
            ),
        ):
            info = path.lstat()
            if (
                not path.is_absolute()
                or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o700
                or path.resolve(strict=True) != path
            ):
                raise ValueError("Unsafe private runtime directory")
        for key, name in (("HOME", "home"), ("CODEX_HOME", "codex"), ("TMPDIR", "tmp")):
            if os.environ.get(key) != str(self.root / name):
                raise ValueError("Private environment mismatch")
        if set(os.environ) - {"HOME", "CODEX_HOME", "TMPDIR", "PATH"} or os.environ.get(
            "PATH"
        ):
            raise ValueError("Expected a sanitized private environment")
        if Path.cwd() != self.root or tempfile.tempdir != str(self.root / "tmp"):
            raise ValueError("Private working or temporary directory mismatch")

    def project(self, path):
        self.check()
        path = Path(path)
        if (
            self.root / "projects" not in path.parents
            or path.resolve(strict=True) != path
            or not path.is_dir()
        ):
            raise ValueError("Expected a private fixture project")
        return path


_private = None
_bound = False


def bind():
    """Operational entry points share coordination. No environment override."""
    global _bound
    _bound = True
    if _private is not None:
        _private.check()
    return _private


def install_private(root, *, run, notify, identity):
    """For a dedicated, sanitized interpreter only. Never switch profiles in place."""
    global _private, _bound
    if _bound:
        raise RuntimeError("Runtime already bound")
    if not all(callable(dep) for dep in (run, notify, identity)):
        raise TypeError("Private dependencies are required")
    runtime = PrivateRuntime(Path(root), run, notify, identity)
    runtime.check()
    _private = runtime
    _bound = True
    return runtime


def coordination_path(name):
    """Only the verified private profile may redirect shared resources."""
    private = bind()
    if name not in ("locks", "registry", "batches", "tmp", "conf"):
        raise ValueError("Unknown runtime directory")
    if private:
        return private.root / name
    if name == "batches":
        return Path.home() / ".few-chat2agent-batches"
    if name == "conf":
        return bundle_root() / "conf"
    base = Path("/tmp")
    if name == "tmp":
        return base
    label = "project-locks" if name == "locks" else "tasks"
    return base / f"few-chat2agent-{label}-{os.getuid()}"
