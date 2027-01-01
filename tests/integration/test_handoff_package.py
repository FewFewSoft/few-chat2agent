"""Static package checks and public CLI checks in a disposable namespace."""

import ast
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fixture_bundle import prepare_bundle, public_command
from isolated_tests import require_isolation

try:
    import tomllib
except ImportError:
    tomllib = None


ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(tomllib, "Package checks require Python 3.11+")
class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = tomllib.loads((ROOT / "pyproject.toml").read_text())
        cls.project = config["project"]
        cls.version = cls.project["version"]
        cls.scripts = config["project"]["scripts"]
        cls.backend = config["build-system"]

    def test_application_version_matches_lock(self):
        self.assertEqual(self.project["name"], "few-chat2agent")
        self.assertEqual(
            self.project["description"],
            "The missing link between AI chatbots and coding agents.",
        )
        self.assertEqual(self.project["license"], "Apache-2.0")
        packages = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
        locked = [pkg for pkg in packages if pkg["name"] == self.project["name"]]
        self.assertEqual(len(locked), 1)
        self.assertEqual(locked[0]["version"], self.version)
        self.assertFalse((ROOT / "convention/version.txt").exists())

    def test_public_commands(self):
        self.assertEqual(
            self.scripts, {"few-chat2agent": "few_chat2agent.dispatch:main"}
        )
        directory = ROOT / "src/few_chat2agent"
        self.assertEqual(self.backend["build-backend"], "uv_build")
        tree = ast.parse((directory / "dispatch.py").read_text())
        registry = next(
            node.value
            for node in tree.body
            if isinstance(node, ast.Assign) and node.targets[0].id == "REGISTRY"
        )
        commands = [
            ast.literal_eval(key) for group in registry.values for key in group.keys
        ]
        self.assertEqual(len(commands), len(set(commands)))
        self.assertEqual(
            set(commands),
            {
                "serve",
                "agent",
                "run",
                "batch",
                "tasks",
                "monitor",
                "manual",
                "notify",
                "cancel-quota-wait",
                "models",
                "setup",
                "start",
                "stop",
                "uninstall",
                "requirements",
                "banner",
                "bridge",
            },
        )
        self.assertEqual(
            {
                path.relative_to(ROOT / "convention").as_posix()
                for path in (ROOT / "convention").rglob("*.py")
            },
            {"opt-ins/selfcare.py"},
        )
        self.assertFalse(list((ROOT / "convention").rglob("*.sh")))
        self.assertFalse((ROOT / "convention" / "internal").exists())
        resources = {
            "few_chat2agent.worker.engines.codex": ["env.sh"],
            "few_chat2agent.bridges.desktop_commander": ["env.sh"],
        }
        for package in resources:
            self.assertTrue(
                (ROOT / "src" / Path(*package.split(".")) / "env.sh").is_file()
            )
        self.assertFalse((ROOT / "release.sh").exists())
        self.assertTrue((ROOT / "convention/FOUNDATION.md").is_file())
        self.assertTrue(list((ROOT / "convention/opt-ins").glob("*.md")))

    def test_installed_resources_and_revision(self):
        from importlib.resources import files

        from alembic.script import ScriptDirectory

        from few_chat2agent.server.persistence import migrations
        from few_chat2agent.shared.bundle import application_fingerprint, bundle_root

        self.assertEqual(bundle_root(), ROOT)
        self.assertRegex(application_fingerprint(), r"^[0-9a-f]{64}$")
        for package in (
            "few_chat2agent.worker.engines.codex",
            "few_chat2agent.bridges.desktop_commander",
        ):
            self.assertTrue(files(package).joinpath("env.sh").is_file())
        scripts = ScriptDirectory.from_config(migrations.configuration())
        head = migrations.current_head(scripts)
        self.assertEqual(scripts.get_bases(), [head])
        self.assertEqual(scripts.get_revision(head).module.revision, head)
        self.assertEqual(
            Path(scripts.get_revision(head).path).name, f"{head}_initial_schema.py"
        )

    def test_retired_batch_worker_refuses_file_dispatch(self):
        with tempfile.TemporaryDirectory() as root:
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-m",
                    "few_chat2agent.worker.retired_batch",
                    "--v2-worker",
                    root,
                ],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("control plane", result.stderr)
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_internal_dependencies(self):
        root = ROOT / "src/few_chat2agent"
        for path in root.rglob("*.py"):
            self.assertTrue(path.is_file() and not path.is_symlink(), path)
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                else:
                    continue
                for name in names:
                    self.assertIn(
                        name.split(".")[0],
                        {"few_chat2agent", "starlette"}
                        | {item.split(">")[0] for item in self.project["dependencies"]}
                        | sys.stdlib_module_names,
                        path,
                    )

    def test_dependency_direction_and_cycles(self):
        from graphlib import TopologicalSorter

        root = ROOT / "src/few_chat2agent"
        modules = {}
        for path in root.rglob("*.py"):
            parts = path.relative_to(root).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
            modules[".".join(("few_chat2agent", *parts))] = ast.parse(path.read_text())
        graph = {name: set() for name in modules}
        for name, tree in modules.items():
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    dependencies = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    dependencies = [
                        node.module + "." + alias.name
                        if node.module + "." + alias.name in modules
                        else node.module
                        for alias in node.names
                    ]
                else:
                    continue
                for dependency in dependencies:
                    if dependency in modules and dependency != name:
                        graph[name].add(dependency)
                    if not dependency.startswith("few_chat2agent."):
                        continue
                    own_layer = name.split(".")[1]
                    target = dependency.split(".")[1]
                    if own_layer == "dispatch":
                        self.assertIn(
                            dependency,
                            {
                                "few_chat2agent.client.cli.entrypoints",
                                "few_chat2agent.client.cli.help_text",
                                "few_chat2agent.shared.bundle",
                                "few_chat2agent.shared.runtime",
                                "few_chat2agent.deployment.cli",
                                "few_chat2agent.server.cli",
                                "few_chat2agent.bridges.cli",
                            },
                            (name, dependency),
                        )
                    if (
                        name.startswith("few_chat2agent.server.api.")
                        and target == "server"
                    ):
                        self.assertNotIn(
                            dependency,
                            (
                                "few_chat2agent.server.cli",
                                "few_chat2agent.server.service",
                            ),
                            (name, dependency),
                        )
                        if name.startswith("few_chat2agent.server.api.routes."):
                            self.assertNotEqual(
                                dependency, "few_chat2agent.server.api.application"
                            )
                    if own_layer == "shared":
                        self.assertEqual(target, "shared", (name, dependency))
                    if own_layer in ("client", "worker"):
                        self.assertNotEqual(target, "server", (name, dependency))
                    if own_layer == "worker" and target == "client":
                        self.assertEqual(
                            dependency,
                            "few_chat2agent.client.transport",
                            (name, dependency),
                        )
                    if own_layer == "server":
                        self.assertNotIn(
                            target,
                            ("client", "deployment", "dispatch"),
                            (name, dependency),
                        )
                        if target == "worker":
                            self.assertTrue(
                                dependency.startswith("few_chat2agent.worker.engines."),
                                (name, dependency),
                            )
                    if name.startswith("few_chat2agent.client.cli."):
                        self.assertNotIn(
                            target, ("deployment", "dispatch"), (name, dependency)
                        )
        TopologicalSorter(graph).prepare()


class PublicCliTests(unittest.TestCase):
    def exercise_public_commands(self, root, command, env, config_root):
        env["FEW_CHAT2AGENT_CONVERSATION"] = "a" * 32
        project = root / "project with spaces"
        project.mkdir()

        def invoke(*args):
            return subprocess.run(
                [*command, *args],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )

        for alias in (
            "run-codex",
            "task-manager",
            "manual-task",
            "notify-task-done",
            "batch",
            "models",
            "cancel-quota-wait",
        ):
            self.assertEqual(invoke(alias + ".sh").returncode, 2)
        for alias in ("run-codex", "task-manager", "manual-task", "notify-task-done"):
            self.assertEqual(invoke(alias).returncode, 2)
        self.assertEqual(invoke("models", "banner").returncode, 2)
        self.assertEqual(invoke("notify", "--cancel-quota-wait", "--all").returncode, 2)
        self.assertEqual(invoke("batch", "--help").returncode, 0)
        for args in (
            ("tasks", project.name, "list"),
            ("manual", "status"),
            ("notify", "start", "fixture", "literal $()"),
            ("cancel-quota-wait", "--all"),
            ("models", "status"),
            ("run", project.name, "--task", "literal $()"),
        ):
            result = invoke(*args)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("unavailable", result.stderr)
        self.assertFalse((config_root / "data/tasks").exists())

    def test_installed_toolchain_dispatch(self):
        require_isolation()
        from unittest.mock import patch

        from few_chat2agent import dispatch as cli
        from few_chat2agent.bridges.desktop_commander import env as desktop_env
        from few_chat2agent.client.cli import run
        from few_chat2agent.deployment import requirements as check_requirements
        from few_chat2agent.worker.engines import handoff_config
        from few_chat2agent.worker.engines.codex import backend
        from few_chat2agent.worker.engines.codex import env as codex_env

        for integration in (codex_env, desktop_env):
            resource = Path(integration.__file__).with_name("env.sh")
            self.assertTrue(resource.is_relative_to(ROOT / "src"))
            self.assertTrue(resource.is_file())

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            nvm = root / "nvm"
            nvm.mkdir()
            calling_dir = Path.cwd()
            self.addCleanup(os.chdir, calling_dir)
            os.chdir(root)
            with patch.dict(
                os.environ,
                {
                    "NVM_DIR": str(nvm),
                    "BUN_INSTALL": str(root / "bun"),
                    "PWD": str(root),
                    "OLDPWD": str(calling_dir),
                },
            ):
                # Codex works without NVM and keeps Bun available.
                codex_env.load_toolchain()
                self.assertEqual(
                    os.environ["PATH"].split(":")[0], str(root / "bun/bin")
                )
                with patch.object(
                    check_requirements, "main", return_value=19
                ) as requirements:
                    self.assertEqual(cli.main(["requirements", "service"]), 19)
                    requirements.assert_called_once_with(
                        "service", toolchain_ok=False, codex=True, desktop=True
                    )

                (nvm / "nvm.sh").write_text(
                    "export NVM_FIXTURE=yes\ncd /\nset -- discarded\n"
                )

                def check_environment():
                    self.assertEqual(Path.cwd(), root)
                    self.assertEqual(os.environ["PWD"], str(root))
                    self.assertEqual(os.environ["OLDPWD"], str(calling_dir))
                    self.assertEqual(os.environ["NVM_FIXTURE"], "yes")

                settings = handoff_config.Settings()
                args = ["project with spaces", "--task", "literal $()"]
                os.environ.pop("NVM_FIXTURE", None)
                with (
                    patch.object(handoff_config, "load", return_value=settings),
                    patch.object(
                        run,
                        "task_input",
                        return_value=(
                            (root, None, b"literal $()", "work", False),
                            {},
                            ["/"],
                        ),
                    ) as parse,
                    patch.object(run, "Client"),
                    patch.object(run, "wait", return_value=23),
                ):
                    self.assertEqual(cli.main(["run", *args]), 23)
                    parse.assert_called_once_with(args, settings=settings)
                    self.assertNotIn("NVM_FIXTURE", os.environ)
                os.environ.pop("NVM_FIXTURE", None)
                backend.prepare_environment()
                check_environment()
                os.environ.pop("NVM_FIXTURE", None)
                with patch.object(
                    check_requirements, "main", return_value=17
                ) as requirements:
                    self.assertEqual(cli.main(["requirements", "tools"]), 17)
                    requirements.assert_called_once_with(
                        "tools", toolchain_ok=True, codex=True, desktop=True
                    )
                self.assertEqual(os.environ["NVM_FIXTURE"], "yes")

                (nvm / "nvm.sh").write_text(
                    "[[ $1 == --no-use ]] || return 9\n"
                    'nvm() { [[ $* == "use --silent default" ]] || return 9; '
                    "export NVM_BIN=/fixture/node; }\n"
                )
                for profile in ("service", "all"):
                    os.environ.pop("NVM_BIN", None)
                    with patch.object(
                        check_requirements, "main", return_value=0
                    ) as requirements:
                        self.assertEqual(cli.main(["requirements", profile]), 0)
                        requirements.assert_called_once_with(
                            profile, toolchain_ok=True, codex=True, desktop=True
                        )
                    self.assertEqual(os.environ["NVM_BIN"], "/fixture/node")
                    self.assertEqual(
                        os.environ["PATH"].split(":")[:2],
                        ["/fixture/node", str(root / "bun/bin")],
                    )

    def test_global_information_defers_operational_imports(self):
        require_isolation()
        code = """
import sys
from few_chat2agent import dispatch
for args in (["--help"], ["--version"]):
    if dispatch.main(args) != 0:
        raise SystemExit(1)
    forbidden = ("few_chat2agent.bridges", "few_chat2agent.worker",
                 "few_chat2agent.deployment", "few_chat2agent.server",
                 "fastapi", "uvicorn", "sqlite3", "alembic", "sqlalchemy")
    loaded = [name for name in sys.modules if name.startswith(forbidden)]
    if loaded:
        raise SystemExit(str(loaded))
"""
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", code],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_installed_help_for_all_commands(self):
        require_isolation()
        import shlex

        with tempfile.TemporaryDirectory(prefix="help fixture ") as name:
            root = prepare_bundle(Path(name))
            env = dict(os.environ, PATH="/usr/bin:/bin")
            for command in (
                (),
                ("run",),
                ("batch",),
                ("tasks",),
                ("monitor",),
                ("manual",),
                ("notify",),
                ("cancel-quota-wait",),
                ("models",),
                ("setup",),
                ("start",),
                ("stop",),
                ("uninstall",),
                ("requirements",),
                ("banner",),
                ("bridge",),
            ):
                result = subprocess.run(
                    public_command(root, *command, "--help"),
                    cwd="/tmp",
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode, 0, (command, result.stderr))
                self.assertIn(
                    shlex.quote(str(root / ".venv/bin/few-chat2agent")), result.stdout
                )

    def test_installed_public_commands(self):
        require_isolation()
        with tempfile.TemporaryDirectory(prefix="package fixture ") as name:
            root = Path(name)
            source = prepare_bundle(root / "bundle")
            home = root / "home"
            home.mkdir()
            env = dict(os.environ, HOME=str(home), CODEX_HOME=str(home / ".codex"))
            self.assertTrue((source / ".venv/bin/few-chat2agent").is_file())
            self.exercise_public_commands(root, public_command(source), env, source)

    def test_bootstrap_refuses_unprepared_environment_without_mutation(self):
        require_isolation()
        from unittest.mock import patch

        from few_chat2agent.shared import bundle

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with patch.object(bundle.sys, "prefix", str(root)):
                with self.assertRaisesRegex(ValueError, "uv tool install --editable ."):
                    bundle.public_command("setup", "--dry-run")
            self.assertFalse((root / ".venv").exists())

    def test_direct_command_does_not_create_environment(self):
        require_isolation()
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with self.assertRaises(FileNotFoundError):
                subprocess.run(public_command(root, "--help"), cwd="/tmp", check=True)
            self.assertFalse((root / ".venv").exists())

    def test_read_only_prepared_environment_status(self):
        require_isolation()
        env = dict(
            os.environ,
            UV_OFFLINE="1",
            UV_NO_CONFIG="1",
            UV_PYTHON_DOWNLOADS="never",
            UV_CACHE_DIR="/tmp/uv-readonly-cache",
            PYTHONDONTWRITEBYTECODE="1",
        )
        command = public_command(ROOT, "manual", "status")
        result = subprocess.run(
            command, cwd="/tmp", env=env, capture_output=True, text=True, timeout=5
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Control plane unavailable", result.stderr)
        self.assertFalse((ROOT / "data/tasks").exists())


if __name__ == "__main__":
    unittest.main()
