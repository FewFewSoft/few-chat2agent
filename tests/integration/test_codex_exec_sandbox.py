"""Opt-in offline exercise of the real npm Codex exec and its tool sandbox."""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


@contextmanager
def responses_fixture(command):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            if self.path != "/v1/responses":
                self.send_error(404)
                return
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            tool_returned = any(
                isinstance(item, dict) and item.get("type") == "function_call_output"
                for item in request.get("input", ())
            )
            if tool_returned:
                item = {
                    "type": "message",
                    "id": "msg_1",
                    "role": "assistant",
                    "status": "completed",
                    "content": [
                        {"type": "output_text", "text": "done", "annotations": []}
                    ],
                }
            else:
                item = {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "exec_command",
                    "status": "completed",
                    "arguments": json.dumps({"cmd": command, "yield_time_ms": 10000}),
                }
            response = {
                "id": "resp_2" if tool_returned else "resp_1",
                "object": "response",
                "status": "completed",
                "output": [item],
                "usage": {
                    "input_tokens": 1,
                    "output_tokens": 1,
                    "total_tokens": 2,
                    "input_tokens_details": {"cached_tokens": 0},
                    "output_tokens_details": {"reasoning_tokens": 0},
                },
            }
            events = [
                (
                    "response.created",
                    {"response": dict(response, status="in_progress", output=[])},
                ),
                ("response.output_item.done", {"item": item, "output_index": 0}),
                ("response.completed", {"response": response}),
            ]
            stream = "".join(
                f"event: {kind}\ndata: {json.dumps(dict(data, type=kind))}\n\n"
                for kind, data in events
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(stream)))
            self.end_headers()
            try:
                self.wfile.write(stream)
            except (BrokenPipeError, ConnectionResetError):
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1"
        finally:
            server.shutdown()
            thread.join()


def fixture_config(url, mode):
    return f"""model = "gpt-5.4"
model_provider = "fixture"
sandbox_mode = "{mode}"
approval_policy = "never"
[model_providers.fixture]
name = "Fixture"
base_url = "{url}"
wire_api = "responses"
supports_websockets = false
"""


@unittest.skipUnless(
    os.environ.get("FEW_CHAT2AGENT_TEST_REAL_NPM"),
    "requires explicit local npm launcher path",
)
class RealCodexExecTests(unittest.TestCase):
    def setUp(self):
        from isolated_tests import require_isolation

        require_isolation()

    @unittest.skipUnless(
        shutil.which("bwrap"), "requires bubblewrap for the namespace proof"
    )
    def test_kernel_namespace_denies_mutation_of_control_files_at_same_uid(self):
        with tempfile.TemporaryDirectory(prefix="codex-control-mount-") as temporary:
            root = Path(temporary)
            control = root / "control"
            project = root / "project"
            for directory in (control, project):
                directory.mkdir(mode=0o700)
            for name in ("fixture-barrier", "fixture-receipt"):
                (control / name).write_bytes(b"untouched")
                (control / name).chmod(0o600)
            probe = """
import json, os, pathlib
control = pathlib.Path('/control')
denied = []
for name in ('fixture-barrier', 'fixture-receipt'):
    target = control / name
    operations = (lambda: target.write_bytes(b'changed'),
                  lambda: target.unlink(),
                  lambda: target.rename(control / ('moved-' + name)))
    for operation in operations:
        try:
            operation()
        except OSError as error:
            denied.append(error.errno)
pathlib.Path('/project/written').touch()
pathlib.Path('/project/evidence.json').write_text(json.dumps({'uid': os.getuid(), 'denied': denied}))
"""
            (project / "probe.py").write_text(probe)
            node = (
                Path(os.environ["FEW_CHAT2AGENT_TEST_REAL_NPM"])
                .absolute()
                .parent.parent
            )
            driver = """
import os, pathlib, subprocess, sys
sys.path.insert(0, '/fixture')
from test_codex_exec_sandbox import responses_fixture, fixture_config
home = pathlib.Path('/project/home')
config = home / '.codex'
config.mkdir(parents=True)
with responses_fixture('/usr/bin/python3 -B /project/probe.py') as url:
    (config / 'config.toml').write_text(fixture_config(url, 'danger-full-access'))
    env = {'HOME': str(home), 'CODEX_HOME': str(config),
           'PATH': '/toolchain/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8'}
    result = subprocess.run(['/toolchain/bin/codex', 'exec', '--skip-git-repo-check',
                             '--ephemeral', '--json', '-'], env=env, cwd='/project',
                            input='Run the fixture command.', text=True, timeout=8)
    sys.exit(result.returncode)
"""
            result = subprocess.run(
                [
                    shutil.which("bwrap"),
                    "--unshare-all",
                    "--unshare-user",
                    "--disable-userns",
                    "--cap-drop",
                    "ALL",
                    "--new-session",
                    "--die-with-parent",
                    "--clearenv",
                    "--ro-bind",
                    "/usr",
                    "/usr",
                    "--symlink",
                    "usr/bin",
                    "/bin",
                    "--symlink",
                    "usr/lib",
                    "/lib",
                    "--symlink",
                    "usr/lib64",
                    "/lib64",
                    "--proc",
                    "/proc",
                    "--dev",
                    "/dev",
                    "--tmpfs",
                    "/tmp",
                    "--ro-bind",
                    str(control),
                    "/control",
                    "--bind",
                    str(project),
                    "/project",
                    "--ro-bind",
                    str(node),
                    "/toolchain",
                    "--ro-bind",
                    str(Path(__file__).resolve()),
                    "/fixture/test_codex_exec_sandbox.py",
                    "--",
                    "/usr/bin/python3",
                    "-B",
                    "-c",
                    driver,
                ],
                capture_output=True,
                text=True,
                timeout=12,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('"type":"turn.completed"', result.stdout)
            evidence = json.loads((project / "evidence.json").read_bytes())
            self.assertEqual(evidence["uid"], os.getuid())
            self.assertEqual(len(evidence["denied"]), 6)
            self.assertEqual(
                sorted(p.name for p in control.iterdir()),
                ["fixture-barrier", "fixture-receipt"],
            )
            self.assertTrue(
                all(p.read_bytes() == b"untouched" for p in control.iterdir())
            )
            self.assertTrue((project / "written").is_file())


if __name__ == "__main__":
    unittest.main()
