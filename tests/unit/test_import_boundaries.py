"""Check nested imports without executing any application entry point."""

import ast
import unittest
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "src/few_chat2agent"
PACKAGE = ROOT.name
DATABASE = {"sqlite3", "sqlalchemy", "alembic"}


def imports(path):
    package = ".".join((PACKAGE, *path.relative_to(ROOT).parent.parts))
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield f"{module}.{alias.name}"
        elif isinstance(node, ast.Call) and node.args:
            function = ast.unparse(node.func).split(".")[-1]
            if function in {"import_module", "__import__"}:
                if isinstance(node.args[0], ast.Constant):
                    yield resolve_name(node.args[0].value, package)
                else:
                    raise AssertionError(f"Unresolved dynamic import in {path}")


class ImportBoundaries(unittest.TestCase):
    def test_application_layers(self):
        for path in ROOT.rglob("*.py"):
            source = path.relative_to(ROOT).as_posix()
            layer = source.split("/")[0]
            for dependency in imports(path):
                with self.subTest(source=source, dependency=dependency):
                    if layer in {"shared", "client", "worker"}:
                        self.assertNotIn(dependency.split(".")[0], DATABASE)
                    if not dependency.startswith(PACKAGE + "."):
                        continue
                    target = dependency.removeprefix(PACKAGE + ".")
                    owner = target.split(".")[0]
                    if layer == "shared":
                        self.assertEqual(owner, "shared")
                    if layer in {"client", "worker"}:
                        self.assertNotIn(owner, {"dispatch", "server"})
                    if source.startswith("client/cli/"):
                        self.assertNotEqual(owner, "deployment")
                    if layer == "server":
                        self.assertNotIn(owner, {"client", "deployment", "dispatch"})
                    if layer == "worker" and owner == "client":
                        self.assertEqual(
                            (source, target),
                            ("worker/supervisor.py", "client.transport.Client"),
                        )
                    if owner == "server" and layer != "server":
                        self.assertIn(
                            (source, target),
                            {
                                ("dispatch.py", "server.cli"),
                                (
                                    "deployment/setup.py",
                                    "server.persistence.control_plane",
                                ),
                                (
                                    "deployment/setup.py",
                                    "server.persistence.migrations",
                                ),
                                (
                                    "deployment/uninstall.py",
                                    "server.persistence.control_plane.offline_quiescent",
                                ),
                            },
                        )

    def test_deployment_inspection_only(self):
        inspection = {
            "setup.py": {
                "offline_plan": {
                    "control_plane.quiescent",
                    "control_plane.offline_boot_change",
                    "control_plane.verify_null_history",
                    "migrations.classify",
                    "migrations.configuration",
                    "migrations.current_head",
                    "migrations.ScriptDirectory",
                    "sqlite3.connect",
                },
                "inspect_backend": {"migrations.current_head"},
                "live_plan": {
                    "migrations.configuration",
                    "migrations.current_head",
                    "migrations.ScriptDirectory",
                },
            },
            "uninstall.py": {"verify_quiescence": {"offline_quiescent"}},
        }
        for filename, functions in inspection.items():
            tree = ast.parse((ROOT / "deployment" / filename).read_text())
            for function in tree.body:
                if not isinstance(function, ast.FunctionDef):
                    continue
                allowed = functions.get(function.name, set())
                for node in ast.walk(function):
                    if isinstance(node, ast.ImportFrom) and (
                        node.module or ""
                    ).startswith(f"{PACKAGE}.server.persistence"):
                        self.assertIn(function.name, functions)
                    if isinstance(node, ast.Attribute) and isinstance(
                        node.value, ast.Name
                    ):
                        if node.value.id in {"control_plane", "migrations", "sqlite3"}:
                            name = ast.unparse(node)
                            if name != "sqlite3.Error":
                                self.assertIn(name, allowed, function.name)
                    if isinstance(node, ast.Name) and node.id == "offline_quiescent":
                        self.assertIn(node.id, allowed, function.name)
