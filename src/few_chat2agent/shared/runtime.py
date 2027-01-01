"""One immutable dependency selection per interpreter, before service imports."""

import os
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from few_chat2agent.shared.bundle import bundle_root

RUNTIME_ROOT = "FEW_CHAT2AGENT_RUNTIME_ROOT"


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
    """Keep the private interpreter separate from operational instances."""
    global _bound
    _bound = True
    if _private is not None:
        _private.check()
    return _private


def instance_layout():
    """Resolve state independently of the installed executable and resources."""
    from few_chat2agent.shared import runtime_storage

    checkout = bundle_root()
    if RUNTIME_ROOT not in os.environ:
        return checkout, None
    value = os.environ[RUNTIME_ROOT]
    root = Path(value)
    if (
        not root.is_absolute()
        or root.anchor != "/"
        or ".." in root.parts
        or any(ord(char) < 32 for char in value)
        or root in checkout.parents
        or (checkout / "data") in (root, *root.parents)
    ):
        raise ValueError(
            f"Invalid {RUNTIME_ROOT}: expected an absolute instance directory"
        )
    try:
        with runtime_storage.directory(root):
            pass
        for name in ("conf", "data"):
            path = root / name
            if runtime_storage.present(path):
                with runtime_storage.directory(path, private=name == "data"):
                    pass
    except OSError as error:
        raise ValueError(f"Invalid {RUNTIME_ROOT}: {error}") from error
    return root, checkout if root != checkout else None


def installed_data(
    *,
    write=False,
    confirm=None,
    require_claimed=False,
    null_only: bool | None = None,
    locked_home=None,
):
    from few_chat2agent.shared import runtime_storage

    root, checkout = instance_layout()
    return runtime_storage.data_root(
        root,
        checkout=checkout,
        write=write,
        confirm=confirm,
        require_claimed=require_claimed,
        null_only=null_only,
        locked_home=locked_home,
    )


def null_bound():
    from few_chat2agent.shared import runtime_storage

    try:
        installed_data(require_claimed=True, null_only=True)
    except (runtime_storage.MissingOwnership, runtime_storage.UnrestrictedOwnership):
        return False
    return True


def worker_environment(data):
    """Keep the worker's implicit CLI routing consistent with its explicit job."""
    env = dict(os.environ)
    if RUNTIME_ROOT in env:
        if installed_data() != data:
            raise ValueError("Worker runtime root does not match service data")
        env[RUNTIME_ROOT] = str(data.parent)
    return env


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


def commission_setup(confirm, *, null_only=False):
    """Only explicit setup supplies first-commissioning authorization."""
    if bind() is not None:
        return coordination_path("data", write=True)
    return installed_data(write=True, confirm=confirm, null_only=null_only)


def coordination_path(name, *, write=False):
    """Resolve application storage without creating it during inspection."""
    from few_chat2agent.shared import runtime_storage

    private = bind()
    if name not in (
        "tmp",
        "conf",
        "manifests",
        "desktop-commander",
        "data",
    ):
        raise ValueError("Unknown runtime directory")
    if name == "conf":
        root = private.root if private else instance_layout()[0]
        return root / "conf"
    if private:
        data = private.root / "data"
        if write:
            runtime_storage.create_directory(data)
        if runtime_storage.present(data):
            with runtime_storage.directory(data):
                pass
    else:
        data = installed_data(write=write)
    if name == "data":
        return data
    path = data / name
    if write:
        runtime_storage.create_directory(path)
    if runtime_storage.present(path):
        with runtime_storage.directory(path):
            pass
    return path
