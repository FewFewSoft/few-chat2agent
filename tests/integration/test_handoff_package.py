"""Static package checks and public CLI checks in a disposable namespace."""

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime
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
        self.assertEqual(self.version, "1.0.0")
        self.assertEqual(
            tomllib.loads((ROOT / "uv.lock").read_text())["package"][0]["version"],
            self.version,
        )
        self.assertFalse((ROOT / "chatbot/version.txt").exists())

    def test_public_commands(self):
        self.assertEqual(self.scripts, {"few-chat2agent": "few_chat2agent.cli:main"})
        directory = ROOT / "src/few_chat2agent"
        self.assertEqual(self.backend["build-backend"], "uv_build")
        tree = ast.parse((directory / "cli/__init__.py").read_text())
        commands = next(
            ast.literal_eval(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign) and node.targets[0].id == "COMMANDS"
        )
        self.assertEqual(
            set(commands),
            {
                "run",
                "batch",
                "tasks",
                "manual",
                "notify",
                "cancel-quota-wait",
                "models",
                "setup",
                "uninstall",
                "requirements",
                "remote-control",
                "bridge",
            },
        )
        self.assertFalse(list((ROOT / "chatbot").rglob("*.py")))
        self.assertFalse(list((ROOT / "chatbot").rglob("*.sh")))
        self.assertFalse((ROOT / "chatbot" / "internal").exists())
        resources = {
            "few_chat2agent.integrations.codex": ["env.sh"],
            "few_chat2agent.integrations.desktop_commander": ["env.sh"],
        }
        for package in resources:
            self.assertTrue(
                (ROOT / "src" / Path(*package.split(".")) / "env.sh").is_file()
            )
        self.assertFalse((ROOT / "release.sh").exists())
        self.assertTrue((ROOT / "chatbot/SYSTEM_PROMPT.md").is_file())
        self.assertTrue(list((ROOT / "chatbot/skills").glob("*.md")))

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
                        {"few_chat2agent"} | sys.stdlib_module_names,
                        path,
                    )

    def test_documented_configuration_matches_defaults(self):
        from few_chat2agent.config import handoff_config as config

        sample = ROOT / "conf.samples/few-chat2agent.jsonc"
        self.assertEqual(
            config.serialize(config.parse(sample.read_text())), config.DEFAULTS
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
                    own_layer = name.split(".")[1:2]
                    target = dependency.split(".")[1:2]
                    if dependency.startswith("few_chat2agent.") and own_layer not in (
                        ["cli"],
                        ["orchestration"],
                        ["__main__"],
                    ):
                        self.assertNotIn(
                            target, (["cli"], ["orchestration"]), (name, dependency)
                        )
        TopologicalSorter(graph).prepare()


class PublicCliTests(unittest.TestCase):
    def exercise_public_commands(self, root, command, env, config_root):
        project = root / "project with spaces"
        project.mkdir()
        (config_root / "conf").mkdir()
        (config_root / "conf/few-chat2agent.jsonc").write_text(
            json.dumps(
                {
                    "type": "few-chat2agent.config",
                    "version": 1,
                    "orchestration": {"live_inspect": False},
                    "notifications": {
                        "capture_metadata": False,
                        "limit_reminder": False,
                    },
                }
            )
        )
        nvm = root / "nvm"
        nvm.mkdir()
        (nvm / "nvm.sh").write_text("export NVM_FIXTURE=yes\ncd /\nset -- discarded\n")
        bun = root / "bun/bin"
        bun.mkdir(parents=True)
        executable = bun / "codex"
        executable.write_text(
            "#!/usr/bin/python3\n"
            "import os, pathlib, sys\n"
            'assert os.environ["NVM_FIXTURE"] == "yes"\n'
            'pathlib.Path("received").write_text(sys.stdin.read())\n'
            'pathlib.Path("parent").write_text(str(os.getppid()))\n'
            'pathlib.Path("supervisor-parent").write_text(pathlib.Path(f"/proc/{os.getppid()}/stat").read_text().rsplit(")", 1)[1].split()[1])\n'
            "sys.exit(7)\n"
        )
        executable.chmod(0o700)
        git = bun / "git"
        git.write_text("#!/bin/sh\nexit 1\n")
        git.chmod(0o700)
        env.update(
            UV_OFFLINE="1",
            UV_PYTHON_DOWNLOADS="never",
            UV_NO_CONFIG="1",
            UV_CACHE_DIR=str(root / "uv-cache"),
            NVM_DIR=str(nvm),
            BUN_INSTALL=str(bun.parent),
            FEW_CHAT2AGENT_CONVERSATION="a" * 32,
        )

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
        self.assertEqual(
            json.loads(invoke("tasks", project.name, "list").stdout),
            {"type": "few-chat2agent.task-list", "version": 1, "tasks": []},
        )
        for mode in ("manual", "notify"):
            started = invoke(mode, "start", "fixture", "literal $()")
            self.assertEqual(started.returncode, 0, started.stderr)
            token = started.stdout.strip()
            self.assertRegex(token, r"^[0-9a-f]{32}$")
            self.assertEqual(invoke(mode, "end", token, "0").returncode, 0)
        self.assertEqual(invoke("cancel-quota-wait", "--all").returncode, 0)
        self.assertEqual(invoke("models", "status").returncode, 0)

        prompt = 'literal quote " and \n$(touch injected) \\ backslash'
        task_file = root / "task file"
        task_file.write_text(prompt)
        self.assertEqual(invoke("run", project.name, task_file.name).returncode, 2)
        for args in (("--task", prompt), ("--task-file", task_file.name)):
            with subprocess.Popen(
                [*command, "run", project.name, *args],
                cwd=root,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            ) as child:
                output, error = child.communicate(timeout=10)
                self.assertEqual(child.returncode, 7, error)
                self.assertIn("FEW_CHAT2AGENT_EXIT_CODE=7", output)
                self.assertEqual((project / "parent").read_text(), str(child.pid))
                self.assertEqual(
                    (project / "supervisor-parent").read_text(), str(os.getpid())
                )
            self.assertTrue((project / "received").read_text().startswith(prompt))
            self.assertFalse((root / "injected").exists())
            self.assertFalse((project / "injected").exists())

        manifest = root / "manifest with spaces.json"
        manifest.write_text(
            json.dumps(
                {
                    "type": "few-chat2agent.batch-manifest",
                    "version": 1,
                    "tasks": [
                        {"id": "fixture", "project": project.name, "prompt": prompt}
                    ],
                }
            )
        )
        batch = invoke("batch", "run", manifest.name)
        self.assertEqual(batch.returncode, 7, batch.stderr)
        self.assertIn("BATCH_ID=", batch.stdout)
        self.assertTrue((project / "received").read_text().startswith(prompt))

    def test_installed_toolchain_dispatch(self):
        require_isolation()
        from types import SimpleNamespace
        from unittest.mock import patch

        from few_chat2agent import cli
        from few_chat2agent.integrations.codex import env as codex_env
        from few_chat2agent.integrations.desktop_commander import env as desktop_env
        from few_chat2agent.system import check_requirements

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
                    requirements.assert_called_once_with("service", toolchain_ok=False)

                (nvm / "nvm.sh").write_text(
                    "export NVM_FIXTURE=yes\ncd /\nset -- discarded\n"
                )
                for command, args in (
                    ("run", ["project with spaces", "--task", "literal $()"]),
                    ("batch", ["run", "manifest with spaces.json"]),
                ):
                    os.environ.pop("NVM_FIXTURE", None)

                    def run(received):
                        self.assertEqual(received, args)
                        self.assertEqual(Path.cwd(), root)
                        self.assertEqual(os.environ["PWD"], str(root))
                        self.assertEqual(os.environ["OLDPWD"], str(calling_dir))
                        self.assertEqual(os.environ["NVM_FIXTURE"], "yes")
                        return 23

                    with patch.dict(
                        sys.modules,
                        {f"few_chat2agent.cli.{command}": SimpleNamespace(main=run)},
                    ):
                        self.assertEqual(cli.main([command, *args]), 23)
                os.environ.pop("NVM_FIXTURE", None)
                with patch.object(
                    check_requirements, "main", return_value=17
                ) as requirements:
                    self.assertEqual(cli.main(["requirements", "tools"]), 17)
                    requirements.assert_called_once_with("tools")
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
                        requirements.assert_called_once_with(profile)
                    self.assertEqual(os.environ["NVM_BIN"], "/fixture/node")
                    self.assertEqual(
                        os.environ["PATH"].split(":")[:2],
                        ["/fixture/node", str(root / "bun/bin")],
                    )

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
                ("manual",),
                ("notify",),
                ("cancel-quota-wait",),
                ("models",),
                ("setup",),
                ("uninstall",),
                ("requirements",),
                ("remote-control",),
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

    def test_source_public_commands(self):
        require_isolation()
        with tempfile.TemporaryDirectory(prefix="public cli ") as name:
            root = Path(name)
            prepare_bundle(root)
            home = root / "home"
            home.mkdir()
            env = dict(os.environ, HOME=str(home), CODEX_HOME=str(home / ".codex"))
            command = public_command(root)
            self.exercise_public_commands(root, command, env, root)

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

        from few_chat2agent.system import bundle

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with patch.object(bundle.sys, "prefix", str(root)):
                with self.assertRaisesRegex(ValueError, "uv tool install --editable ."):
                    bundle.public_command("setup", "--preview")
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
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("0 active tasks", result.stdout)
        self.assertFalse(Path("/tmp/few-chat2agent-tasks-" + str(os.getuid())).exists())

    def test_models_refresh_public_entry_point(self):
        require_isolation()
        with tempfile.TemporaryDirectory(prefix="public-cli-") as name:
            root = Path(name)
            prepare_bundle(root)
            for entry in ("home", "codex", "conf"):
                (root / entry).mkdir(mode=0o700)
            (root / "conf/few-chat2agent.jsonc").write_text(
                json.dumps(
                    {
                        "type": "few-chat2agent.config",
                        "version": 1,
                        "agents": {"codex": {"model": "fixture-model"}},
                    }
                )
            )
            source = root / "codex/models_cache.json"
            source.write_text(
                json.dumps(
                    {
                        "fetched_at": datetime.now(UTC).isoformat(),
                        "client_version": "0.169.0",
                        "models": [
                            {
                                "slug": "fixture-model",
                                "visibility": "list",
                                "supported_reasoning_levels": [{"effort": "medium"}],
                                "default_reasoning_level": "medium",
                            }
                        ],
                    }
                )
            )
            env = dict(
                os.environ,
                HOME=str(root / "home"),
                CODEX_HOME=str(root / "codex"),
                UV_OFFLINE="1",
                UV_NO_CONFIG="1",
                UV_PYTHON_DOWNLOADS="never",
                UV_CACHE_DIR=str(root / "cache"),
            )
            command = public_command(root, "models")

            def invoke(action):
                return subprocess.run(
                    [*command, action],
                    cwd=root,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )

            refreshed = invoke("refresh")
            self.assertEqual(refreshed.returncode, 0, refreshed.stderr)
            self.assertIn(
                "Model: fixture-model (conf/few-chat2agent.jsonc)", refreshed.stdout
            )
            self.assertIn("Codex models_cache.json", refreshed.stdout)
            self.assertIn(
                "fixture-model: medium; default effort: medium", refreshed.stdout
            )
            snapshot = root / "data/model-catalog.json"
            before = snapshot.read_bytes()
            source.write_text("{")
            failed = invoke("refresh")
            self.assertEqual(failed.returncode, 1)
            self.assertIn("refresh unavailable", failed.stderr)
            self.assertEqual(failed.stdout, refreshed.stdout)
            self.assertEqual(snapshot.read_bytes(), before)
            status = invoke("status")
            self.assertEqual(status.returncode, 0, status.stderr)
            self.assertEqual(status.stdout, refreshed.stdout)


if __name__ == "__main__":
    unittest.main()
