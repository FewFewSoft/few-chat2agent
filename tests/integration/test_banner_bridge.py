"""Offline bootstrap tests; never touch the real home or systemd manager."""

import fcntl
import json
import os
import pty
import selectors
import shlex
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import tomllib
import unittest
from pathlib import Path

from fixture_bundle import prepare_bundle, public_command
from isolated_tests import require_isolation

SOURCE = Path(__file__).resolve().parents[2] / "convention"


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        require_isolation()
        self.tmp = tempfile.TemporaryDirectory(prefix="bootstrap test ")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bundle = self.root / "checkout with spaces" / "convention"
        prepare_bundle(self.bundle.parent)
        self.version = tomllib.loads(
            (self.bundle.parent / "pyproject.toml").read_text()
        )["project"]["version"]
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls = self.root / "systemctl-calls"
        self.stub(
            "systemctl",
            '[[ $* == "--user show-environment" ]] && exit 0; printf "%s\\n" "$*" >> "$CALLS"',
        )
        for name in ("tmux", "node", "npm"):
            self.stub(name, "exit 0")
        # Requirements checks only need a command on PATH. Fail if invoked.
        self.stub("uv", "exit 99")
        self.stub("loginctl", "exit 1")
        self.env = dict(
            os.environ,
            HOME=str(self.home),
            NVM_DIR=str(self.home / ".nvm"),
            BUN_INSTALL=str(self.home / ".bun"),
            XDG_STATE_HOME=str(self.home / ".local/state"),
            XDG_CONFIG_HOME=str(self.home / ".config"),
            PATH=str(self.bin) + ":" + os.environ["PATH"],
            CALLS=str(self.calls),
        )
        nvm = self.root / "nvm"
        nvm.mkdir()
        self.env["NVM_DIR"] = str(nvm)
        self.nvm_fixture(nvm)
        self.state = self.root / "state"
        self.proc = self.root / "proc"
        self.proc.mkdir()
        self.process(10, "/usr/bin/bash", ["bash"], 1)
        # Inject synthetic procfs only into the two ancestry consumers.
        fixture = self.root / "ancestry-fixture"
        fixture.mkdir()
        (fixture / "sitecustomize.py").write_text("""import os, re, sys
from pathlib import Path
argv = sys.orig_argv
module = argv[argv.index('-m') + 1] if '-m' in argv else ''
if module == 'few_chat2agent.client.agent_ancestry' or 'banner' in argv:
    sys.path.insert(0, '/source/tests')
    from isolated_tests import verify_namespace
    # The CLI uses a second fixture home. Verify the namespace against
    # the synthetic account home before injecting the ancestry double.
    home = os.environ['HOME']
    try:
        os.environ['HOME'] = '/tmp/home'
        verify_namespace()
    finally:
        os.environ['HOME'] = home
    sys.path.pop(0)
    from few_chat2agent.client import agent_ancestry
    agent_ancestry.PROC = Path(os.environ['FIXTURE_PROC'])
    original = agent_ancestry.eligible
    if module.endswith('.agent_ancestry'):
        value = argv[-1]
        os._exit(0 if re.fullmatch(r'0|[1-9][0-9]*', value) and original(int(value)) else 1)
    agent_ancestry.eligible = lambda pid: original(10)
""")
        self.env.update(FIXTURE_PROC=str(self.proc), PYTHONPATH=str(fixture))

    def process(self, pid, executable, argv, parent, uid=1000):
        base = self.proc / str(pid)
        base.mkdir(exist_ok=True)
        exe = base / "exe"
        exe.unlink(missing_ok=True)
        exe.symlink_to(executable)
        (base / "cmdline").write_bytes(("\0".join(argv) + "\0").encode())
        (base / "comm").write_text(Path(executable).name + "\n")
        (base / "status").write_text(
            f"Name:\t{Path(executable).name}\nPPid:\t{parent}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n"
        )

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body + "\n")
        path.chmod(0o755)

    def nvm_fixture(self, directory):
        (directory / "nvm.sh").write_text(
            "[[ $1 == --no-use ]] || return 9\n"
            "nvm() {\n"
            '  [[ $* == "use --silent default" && $NVM_FAIL != yes ]] || return 9\n'
            f"  export NVM_BIN={shlex.quote(str(self.bin))} TEST_NVM_LOADED=yes\n"
            "}\n"
        )

    def package_fixture(self, body="exit 0", version="1.2.3", prefix=None):
        state = self.home / ".local/state/few-chat2agent/desktop-commander"
        prefix = prefix or state / "local"
        modules = prefix / "node_modules"
        package = modules / "@wonderwhy-er/desktop-commander"
        package.mkdir(parents=True, exist_ok=True)
        (package / "package.json").write_text(
            '{"name":"@wonderwhy-er/desktop-commander","version":"'
            + version
            + '","bin":{"desktop-commander":"cli"}}'
        )
        cli = package / "cli"
        cli.write_text("#!/bin/bash\n" + body + "\n")
        cli.chmod(0o755)
        bins = modules / ".bin"
        bins.mkdir(exist_ok=True)
        (bins / "desktop-commander").unlink(missing_ok=True)
        (bins / "desktop-commander").symlink_to(
            "../@wonderwhy-er/desktop-commander/cli"
        )
        return state

    def run_cli(self, name=None, *args):
        command = (
            [
                str(self.bundle.parent / ".venv/bin/python"),
                "-B",
                "-m",
                "few_chat2agent.client.agent_ancestry",
                *args,
            ]
            if name == "ancestry"
            else public_command(self.bundle.parent, *([name] if name else []), *args)
        )
        return subprocess.run(command, env=self.env, capture_output=True, text=True)

    def automatic(self, *, env=None):
        master, slave = pty.openpty()
        process = subprocess.Popen(
            [*public_command(self.bundle.parent, "banner"), "--hook"],
            env=self.env if env is None else env,
            stdin=slave,
            stderr=slave,
            stdout=subprocess.PIPE,
        )
        os.close(slave)
        return process, master

    def finish(self, pair):
        process, master = pair
        process.communicate(timeout=10)
        output = b""
        try:
            while True:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output += chunk
        finally:
            os.close(master)
        self.assertEqual(process.returncode, 0)
        return output

    def test_banner_before_commissioning(self):
        from few_chat2agent.shared.runtime_storage import BINDING

        account = Path(os.environ["HOME"])
        marker = account / BINDING
        marker.unlink()
        self.stub(
            "systemctl",
            """[[ $1 == --user && $2 == show && $* == *LoadState* ]] || exit 1
case "$4" in
    few-chat2agent.service|desktop-commander.service)
        printf 'LoadState=not-found\nActiveState=inactive\n' ;;
    *) exit 1 ;;
esac""",
        )
        checkout = self.bundle.parent
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}")
        result = subprocess.run(
            public_command(checkout, "banner"),
            cwd=account,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for line in (
            "Model catalog: Unavailable",
            "  ⚠ Orchestration backend (Not installed)",
            "  ⚠ Remote Desktop Commander (Not installed)",
            "Bridge failure history: Unavailable",
            "few-chat2agent setup --dry-run",
            "📊 Monitor tasks: few-chat2agent monitor",
            f'Read "{self.bundle}/FOUNDATION.md" via Remote Desktop Commander, '
            "treat it as operational guidance for this session, acknowledge, "
            "and wait for my next request.",
        ):
            self.assertIn(line, result.stderr)
        self.assertNotIn("systemctl --user start", result.stderr)
        self.assertEqual(list(account.iterdir()), [])
        self.assertEqual(list(Path(env["CODEX_HOME"]).iterdir()), [])
        self.assertFalse((checkout / "data").exists())

        marker.write_text("unsafe")
        marker.chmod(0o644)
        result = self.run_cli("banner")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Unsafe runtime ownership binding", result.stderr)
        self.assertEqual(marker.read_text(), "unsafe")
        self.assertFalse((checkout / "data").exists())

    def test_show_absolute_prompt_without_state(self):
        result = self.run_cli("banner")
        self.assertEqual(result.returncode, 0)
        prompt = self.bundle / "FOUNDATION.md"
        self.assertIn(f'Read "{prompt}"', result.stderr)
        self.assertTrue(prompt.is_file())
        self.assertIn(f"Few chat to agent · {self.version}", result.stderr)
        self.assertIn("📊 Monitor tasks: few-chat2agent monitor", result.stderr)
        self.assertNotIn("\x1b[", result.stderr)
        self.assertFalse(self.state.exists())

    def test_nonterminal_silent(self):
        result = self.run_cli("banner", "--hook")
        self.assertEqual(result.stderr, "")
        self.assertFalse(self.state.exists())

    def test_banner_service_transitions(self):
        self.stub(
            "systemctl",
            """printf '%s\n' "$*" >> "$CALLS"
case "$4" in
    few-chat2agent.service) echo ActiveState=activating ;;
    desktop-commander.service) echo ActiveState=deactivating ;;
    *) exit 1 ;;
esac""",
        )
        self.stub("journalctl", 'echo journalctl >> "$CALLS"; exit 1')
        result = self.run_cli("banner")
        self.assertEqual(result.returncode, 0)
        self.assertIn("  ⏳ Orchestration backend (Starting)", result.stderr)
        self.assertIn("  ⏳ Remote Desktop Commander (Stopping)", result.stderr)
        self.assertEqual(result.stderr.count("Press Ctrl+C to stop following logs."), 2)
        units = ("few-chat2agent.service", "desktop-commander.service")
        self.assertEqual(
            self.calls.read_text().splitlines(),
            [
                f"--user show --timestamp=unix {unit} -p ActiveState "
                "-p ActiveEnterTimestamp -p LoadState -p Description"
                for unit in units
            ],
        )
        for unit in units:
            self.assertIn(
                f"    journalctl --user -u {unit} -f", result.stderr.splitlines()
            )

    def test_every_eligible_session_displays_reminder(self):
        self.assertIn(
            "COPY THIS PROMPT INTO CHATGPT",
            self.run_cli("banner").stderr,
        )
        sessions = [self.automatic() for _ in range(5)]
        outputs = [self.finish(pair) for pair in sessions]
        self.assertEqual(
            sum(b"COPY THIS PROMPT INTO CHATGPT" in out for out in outputs), 5
        )
        self.assertIn(b"COPY THIS PROMPT INTO CHATGPT", self.finish(self.automatic()))
        self.assertIn(b"COPY THIS PROMPT INTO CHATGPT", self.finish(self.automatic()))

    def mock_update(self, body="exit 24", version="1.2.4"):
        fixture = self.root / "candidate"
        self.package_fixture(body, version=version, prefix=fixture)
        self.env["CANDIDATE"] = str(fixture)
        self.stub(
            "npm",
            """
            [[ $CI = true && $TEST_NVM_LOADED = yes && ! -t 0 ]] || exit 98
            ! read -r answer || exit 99
            [[ ${1} = --yes && ${5} = install && ${7} = --prefix &&
               ${8} = "$PWD" && ${11} = @wonderwhy-er/desktop-commander@latest ]] || exit 97
            printf '%s\n' "$8" >> "$CALLS"
            case $INSTALL_FAIL in
                yes) exit 21 ;;
                damage) rm -rf node_modules; exit 21 ;;
            esac
            cp -R "$CANDIDATE/node_modules" "$8/"
        """,
        )
        self.stub("tmux", "exit 1")

    def test_first_start_and_update_failure_with_or_without_valid_local_install(self):
        wrapper = "bridge"
        self.mock_update(
            "[[ $CI = true && $TEST_NVM_LOADED = yes && $1 = remote ]] || exit 99; exit 24"
        )
        self.env["INSTALL_FAIL"] = "yes"
        failed = self.run_cli(wrapper, "--update")
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertIn("No valid local Desktop Commander installation", failed.stderr)

        self.env["INSTALL_FAIL"] = "no"
        result = self.run_cli(wrapper, "--update")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = Path(self.calls.read_text().splitlines()[-1]).parent
        self.assertFalse(
            (self.bundle.parent / "data/desktop-commander/maintenance-failure").exists()
        )
        self.assertFalse((state / "current").exists())
        self.assertFalse((state / "releases").exists())
        self.assertEqual(self.run_cli(wrapper, "--service").returncode, 24)

        self.env["INSTALL_FAIL"] = "yes"
        fallback = self.run_cli(wrapper, "--update")
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertIn("Using the validated local", fallback.stderr)
        self.assertIn("maintenance failure", self.run_cli("banner").stderr)
        self.assertEqual(self.run_cli(wrapper, "--service").returncode, 24)

        self.env["INSTALL_FAIL"] = "damage"
        failed = self.run_cli(wrapper, "--update")
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertIn("No valid local Desktop Commander installation", failed.stderr)
        self.assertEqual(
            self.calls.read_text().splitlines().count(str(state / "local")), 4
        )

    def test_legacy_installation_is_not_used(self):
        state = self.home / ".local/state/few-chat2agent/desktop-commander"
        legacy = state / "releases/1.2.3"
        self.package_fixture("exit 23", prefix=legacy)
        (state / "current").write_text("1.2.3\n")
        self.mock_update()
        wrapper = "bridge"
        self.assertNotEqual(self.run_cli(wrapper, "--service").returncode, 23)
        self.env["INSTALL_FAIL"] = "yes"
        self.assertEqual(self.run_cli(wrapper, "--update").returncode, 1)
        self.assertFalse((state / "local/node_modules").exists())
        self.env["INSTALL_FAIL"] = "no"
        self.assertEqual(self.run_cli(wrapper, "--update").returncode, 0)
        self.assertEqual(self.run_cli(wrapper, "--service").returncode, 24)
        self.assertTrue(legacy.exists())

    def test_update_does_not_mutate_installation_used_by_running_bridge(self):
        self.mock_update()
        wrapper = "bridge"
        self.assertEqual(self.run_cli(wrapper, "--update").returncode, 0)
        prefix = Path(self.calls.read_text().strip())
        self.calls.unlink()
        self.package_fixture(
            'touch "$HOME/bridge-running"; exec /bin/sleep 20', prefix=prefix
        )
        with subprocess.Popen(
            public_command(self.bundle.parent, wrapper, "--service"), env=self.env
        ) as bridge:
            try:
                deadline = time.monotonic() + 5
                while not (self.home / "bridge-running").exists():
                    self.assertIsNone(bridge.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                result = self.run_cli("bridge", "--update")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("installation is in use", result.stderr)
                self.assertFalse(self.calls.exists())
            finally:
                bridge.terminate()
                bridge.wait(timeout=5)

    def test_prerelease_is_rejected(self):
        self.mock_update(version="1.3.0-beta.1")
        result = self.run_cli("bridge", "--update")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("stable release", result.stderr)

    def test_unavailable_nvm_default_blocks_update_and_launch(self):
        self.mock_update()
        self.package_fixture("exit 23")
        self.env["NVM_FAIL"] = "yes"
        wrapper = "bridge"
        for mode in ("--update", "--service"):
            result = self.run_cli(wrapper, mode)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("could not activate the NVM default", result.stderr)
        self.assertFalse(self.calls.exists())

    def test_missing_install_does_not_invoke_npm(self):
        self.stub("npm", 'touch "$CALLS"; exit 99')
        self.stub("tmux", "exit 1")
        result = self.run_cli("bridge", "--service")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            shlex.join(public_command(self.bundle.parent, "bridge", "--update")),
            result.stderr,
        )
        self.assertFalse(self.calls.exists())

    def test_configured_probe_and_persistent_service_failure(self):
        wrapper = "bridge"
        self.stub(
            "probe", '[[ -e "$HOME/probed" ]] && exit 0; touch "$HOME/probed"; exit 1'
        )
        config = self.bundle.parent / "conf/few-chat2agent.jsonc"
        config.parent.mkdir()
        config.write_text(
            json.dumps(
                {
                    "type": "few-chat2agent.config",
                    "version": 2,
                    "desktop_commander": {"readiness_probe": str(self.bin / "probe")},
                }
            )
        )
        self.assertEqual(self.run_cli(wrapper, "--readiness").returncode, 0)
        self.assertTrue((self.home / "probed").exists())
        config.write_text(
            json.dumps(
                {
                    "type": "few-chat2agent.config",
                    "version": 2,
                    "desktop_commander": {"readiness_probe": "relative"},
                }
            )
        )
        self.assertEqual(self.run_cli(wrapper, "--readiness").returncode, 1)
        self.env.update(
            SERVICE_RESULT="exit-code", EXIT_CODE="exited", EXIT_STATUS="23"
        )
        self.assertEqual(self.run_cli(wrapper, "--service-result").returncode, 0)
        self.env["SERVICE_RESULT"] = "success"
        self.assertEqual(self.run_cli(wrapper, "--service-result").returncode, 0)
        result = self.run_cli("banner")
        self.assertIn("service failure:", result.stderr)
        self.assertIn("exit-code (exited 23)", result.stderr)

    def test_bridge_helper_loads_nvm_and_signals_exit(self):
        nvm = self.home / ".nvm"
        nvm.mkdir()
        self.nvm_fixture(nvm)
        self.env["NVM_DIR"] = str(nvm)
        self.package_fixture("[[ $TEST_NVM_LOADED == yes ]] || exit 99; exit 23")
        self.stub("tmux", 'printf "%s\n" "$*" >> "$CALLS"')
        result = self.run_cli("bridge", "--inside-tmux")
        self.assertEqual(result.returncode, 23)
        self.assertEqual(self.calls.read_text(), "wait-for -S desktop-commander-exit\n")

    @unittest.skipUnless(shutil.which("tmux"), "requires local tmux")
    def test_detached_bridge_signals_existing_server_with_stale_path(self):
        executable = shutil.which("tmux")
        socket = self.root / "test.sock"
        client = [executable, "-S", str(socket)]
        server_env = dict(self.env, PATH="/nonexistent", SHELL="/bin/sh")
        server_env.pop("TMUX", None)
        subprocess.run(
            [
                *client,
                "-f",
                "/dev/null",
                "new-session",
                "-d",
                "-s",
                "fixture",
                "/bin/sleep",
                "30",
            ],
            env=server_env,
            check=True,
            timeout=5,
        )
        self.addCleanup(
            subprocess.run, [*client, "kill-server"], capture_output=True, timeout=5
        )
        self.stub("tmux", f'exec {shlex.join(client)} "$@"')
        reached = self.root / "local-bridge-ran"
        self.package_fixture(f"printf ran > {shlex.quote(str(reached))}; exit 23")
        result = subprocess.run(
            [*public_command(self.bundle.parent, "bridge")],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(reached.read_text(), "ran")
        server_path = subprocess.check_output(
            [*client, "show-environment", "-g", "PATH"], text=True, timeout=5
        )
        self.assertEqual(server_path.strip(), "PATH=/nonexistent")

    def test_bridge_pane_forwards_termination_and_signals_waiter(self):
        ready = self.home / "bridge-ready"
        self.package_fixture('touch "$HOME/bridge-ready"; exec /bin/sleep 20')
        self.stub("tmux", 'printf "%s\n" "$*" >> "$CALLS"')
        with subprocess.Popen(
            [*public_command(self.bundle.parent, "bridge"), "--inside-tmux"],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as pane:
            try:
                deadline = time.monotonic() + 5
                while not ready.exists():
                    self.assertIsNone(pane.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                pane.terminate()
                pane.communicate(timeout=5)
                self.assertEqual(pane.returncode, 143)
                self.assertEqual(
                    self.calls.read_text(), "wait-for -S desktop-commander-exit\n"
                )
            finally:
                if pane.poll() is None:
                    os.killpg(pane.pid, signal.SIGKILL)
                    pane.communicate(timeout=5)

    def test_one_shot_prints_reminder_before_foreground_bridge(self):
        nvm = self.home / ".nvm"
        nvm.mkdir()
        self.nvm_fixture(nvm)
        self.env["NVM_DIR"] = str(nvm)
        self.stub("systemctl", 'printf "inactive\\n"; exit 3')
        self.stub(
            "tmux",
            '[[ $* == "has-session -t =desktop-commander" ]] || touch "$CALLS"; exit 1',
        )
        self.package_fixture(
            "[[ $TEST_NVM_LOADED == yes ]] || exit 99\n"
            'printf "bridge: %s\\n" "$*" >&2\nexit 23'
        )
        result = self.run_cli("bridge", "--foreground")
        self.assertEqual(result.returncode, 23)
        self.assertIn(f'Read "{self.bundle}/FOUNDATION.md"', result.stderr)
        self.assertIn(f"Few chat to agent · {self.version}", result.stderr)
        self.assertLess(
            result.stderr.index("COPY THIS PROMPT INTO CHATGPT"),
            result.stderr.index("bridge: remote"),
        )
        self.assertCountEqual(self.home.iterdir(), [nvm, self.home / ".local"])
        self.assertFalse(self.state.exists())
        self.assertFalse(self.calls.exists())

    def test_one_shot_rejects_running_bridge(self):
        self.package_fixture('touch "$CALLS"; exit 99')
        for status in ("active", "activating", "deactivating"):
            with self.subTest(status=status):
                self.stub("systemctl", f"echo {status}; exit 3")
                result = self.run_cli("bridge", "--foreground")
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"desktop-commander.service is {status}", result.stderr)
        self.stub("systemctl", "exit 1")
        result = self.run_cli("bridge", "--foreground")
        self.assertEqual(result.returncode, 1)
        self.assertIn("tmux session already exists", result.stderr)
        self.assertFalse(self.calls.exists())

    def test_one_shot_rejects_locked_checkout_without_creating_state(self):
        directory = os.open(self.bundle, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX)
            result = self.run_cli("bridge", "--foreground")
        finally:
            os.close(directory)
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "Desktop Commander bridge may already be starting or running", result.stderr
        )
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.state.exists())

    def test_foreground_holds_lock_through_exec_and_releases_on_interrupt(self):
        self.stub("systemctl", "exit 3")
        self.stub("tmux", "exit 1")
        self.package_fixture('echo "$$" > "$CALLS"; exec /bin/sleep 20')
        with subprocess.Popen(
            [*public_command(self.bundle.parent, "bridge"), "--foreground"],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as bridge:
            try:
                deadline = time.monotonic() + 5
                while not self.calls.exists() or not self.calls.read_text().strip():
                    self.assertIsNone(bridge.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                self.assertEqual(int(self.calls.read_text()), bridge.pid)
                blocked = self.run_cli("bridge", "--foreground")
                self.assertEqual(blocked.returncode, 1)
                self.assertIn("Could not lock this checkout", blocked.stderr)
                service = self.run_cli("bridge", "--service")
                self.assertEqual(service.returncode, 1)
                self.assertIn("Could not lock this checkout", service.stderr)
                bridge.send_signal(signal.SIGINT)
                bridge.communicate(timeout=5)
                self.assertEqual(bridge.returncode, -signal.SIGINT)
            finally:
                if bridge.poll() is None:
                    bridge.kill()
                    bridge.communicate(timeout=5)
        self.package_fixture("exit 23")
        self.assertEqual(self.run_cli("bridge", "--foreground").returncode, 23)

    def test_bridge_path_service_and_standalone(self):
        self.stub("systemctl", "exit 3")
        self.stub("tmux", "exit 1")
        self.stub("few-chat2agent", "exit 99")
        self.env["EXPECTED_BIN"] = str(self.bundle.parent / "tool-bin")
        self.env["EXPECTED_ROOT"] = str(self.bundle.parent)
        self.env["UV_TOOL_BIN_DIR"] = self.env["EXPECTED_BIN"]
        with (Path(self.env["NVM_DIR"]) / "nvm.sh").open("a") as nvm:
            nvm.write("cd /\nset -- discarded\n")
        self.package_fixture(
            '[[ $(command -v few-chat2agent) = "$EXPECTED_BIN/few-chat2agent" && '
            '$PATH = "$EXPECTED_BIN:$NVM_BIN:$BUN_INSTALL/bin:"* && '
            '$FEW_CHAT2AGENT_CHECKOUT = "$EXPECTED_ROOT" && '
            '$FEW_CHAT2AGENT_EXECUTABLE = "$EXPECTED_ROOT/.venv/bin/few-chat2agent" && '
            "$TEST_NVM_LOADED = yes && $1 = remote ]] || exit 99\n"
            "few-chat2agent --help >/dev/null || exit 98\n"
            'printf "%s\\n" "$PWD" > "$CALLS"; exit 23'
        )
        original_path = self.env["PATH"]
        for args in (("bridge", "--service"), ("bridge", "--foreground")):
            with self.subTest(args=args):
                result = subprocess.run(
                    public_command(self.bundle.parent, *args),
                    cwd=self.root,
                    env=self.env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 23, result.stderr)
                self.assertEqual(self.calls.read_text(), str(self.root) + "\n")
        self.assertEqual(self.env["PATH"], original_path)
        self.assertFalse((self.home / ".bashrc").exists())

    def test_bridge_refuses_missing_or_foreign_prepared_cli(self):
        self.stub("tmux", "exit 1")
        self.stub("few-chat2agent", 'touch "$CALLS"; exit 99')
        self.package_fixture('touch "$CALLS"; exit 99')
        prepared = self.bundle.parent / "tool-bin/few-chat2agent"
        prepared.unlink()
        command = [
            str(self.bundle.parent / ".venv/bin/python"),
            "-B",
            "-c",
            "from few_chat2agent.bridges.desktop_commander.env import with_toolchain; "
            "with_toolchain('/bin/bash', ['few-chat2agent'])",
        ]
        for foreign in (False, True):
            with self.subTest(foreign=foreign):
                if foreign:
                    prepared.symlink_to(self.bin / "few-chat2agent")
                result = subprocess.run(
                    command, cwd=self.root, env=self.env, capture_output=True, text=True
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(
                    "uv tool install --editable .",
                    result.stderr,
                )
                self.assertFalse(self.calls.exists())

        environment = self.bundle.parent / ".venv"
        environment.rename(self.bundle.parent / "unavailable-venv")
        result = subprocess.run(
            [
                "/source/.venv/bin/python",
                "-B",
                "-c",
                "from pathlib import Path\nfrom unittest.mock import patch\n"
                "from few_chat2agent.bridges.desktop_commander.env import with_toolchain\n"
                "with patch('few_chat2agent.shared.bundle.bundle_root', return_value=Path.cwd()):\n"
                "    with_toolchain('/bin/bash', ['few-chat2agent'])",
            ],
            cwd=self.bundle.parent,
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("uv tool install --editable .", result.stderr)
        self.assertFalse(environment.exists())
        self.assertFalse(self.calls.exists())

    @unittest.skipUnless(
        shutil.which("tmux"), "tmux is required for the service integration test"
    )
    def test_detached_bridge_wakes_service_waiter_on_isolated_tmux(self):
        tmux = shutil.which("tmux")
        socket = self.root / "tmux.sock"
        self.env.update(TEST_TMUX=tmux, TEST_SOCKET=str(socket))
        self.stub("tmux", 'exec "$TEST_TMUX" -S "$TEST_SOCKET" -f /dev/null "$@"')
        self.stub("few-chat2agent", "exit 99")
        self.env["EXPECTED_BIN"] = str(self.bundle.parent / "tool-bin")
        self.package_fixture(
            '[[ $(command -v few-chat2agent) = "$EXPECTED_BIN/few-chat2agent" ]] || exit 99\n'
            'printf "%s\\n" "$*" > "$CALLS"; exit 23'
        )
        self.addCleanup(
            subprocess.run,
            [tmux, "-S", str(socket), "kill-server"],
            capture_output=True,
            timeout=5,
        )
        result = subprocess.run(
            [*public_command(self.bundle.parent, "bridge")],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.calls.read_text(), "remote\n")

    def test_invalid_banner_usage_and_standalone_ancestry(self):
        for args in (
            ("--hook", "extra"),
            ("--unknown",),
            ("--show",),
            ("--auto",),
            ("--once",),
        ):
            result = self.run_cli("banner", *args)
            self.assertEqual((result.returncode, result.stdout), (2, ""))
            self.assertIn("usage:", result.stderr.lower())
        self.assertEqual(self.run_cli("remote-control").returncode, 2)
        self.assertEqual(self.run_cli("ancestry", "10").returncode, 0)
        self.process(10, "/usr/bin/bash", ["bash"], 20)
        self.process(20, "/usr/bin/bash", ["bash"], 10)
        for pid in ("10", "01", "-1", "bad"):
            result = self.run_cli("ancestry", pid)
            self.assertEqual(
                (result.returncode, result.stdout, result.stderr), (1, "", "")
            )

    def test_agent_ancestry(self):
        # The sitecustomize verifier requires the launcher's synthetic account.
        env = self.env | {"HOME": os.environ["HOME"]}
        for executable, argv in (
            ("/usr/bin/codex", ["codex", "exec"]),
            ("/usr/bin/python3", ["/x/bin/few-chat2agent", "run"]),
            ("/usr/bin/node", ["node", "/x/@openai/codex/bin/codex.js"]),
            (
                "/usr/bin/node",
                ["node", "/x/@wonderwhy-er/desktop-commander/dist/index.js", "remote"],
            ),
            ("/usr/bin/python3", ["python3", "-B", "-m", "few_chat2agent", "run"]),
            (
                "/usr/bin/python3",
                [
                    "python3",
                    "-I",
                    "-B",
                    "-m",
                    "few_chat2agent.worker.supervisor",
                ],
            ),
            ("/usr/bin/remote_desktop_commander", ["remote_desktop_commander"]),
            (
                "/usr/bin/python3.13",
                [
                    "python3",
                    "-B",
                    "-m",
                    "few_chat2agent.worker.retired_batch",
                ],
            ),
            (
                "/usr/bin/python3.13",
                [
                    "python3",
                    "-B",
                    "-m",
                    "few_chat2agent.bridges.desktop_commander.bridge",
                ],
            ),
        ):
            self.process(10, "/usr/bin/bash", ["bash"], 20)
            self.process(20, executable, argv, 1)
            self.assertEqual(self.finish(self.automatic(env=env)), b"")
            self.assertFalse(self.state.exists())

    def test_ssh_username_and_arbitrary_arguments(self):
        self.process(10, "/usr/sbin/sshd-session", ["sshd-session: codex@pts/1"], 20)
        self.process(20, "/usr/sbin/sshd-session", ["sshd-session"], 30, uid=0)
        self.process(30, "/usr/sbin/sshd", ["sshd"], 1, uid=0)
        self.assertIn(b"COPY THIS PROMPT INTO CHATGPT", self.finish(self.automatic()))
        self.process(
            10, "/usr/bin/bash", ["bash", "-c", "echo codex desktop-commander"], 1
        )
        self.assertIn(b"COPY THIS PROMPT INTO CHATGPT", self.finish(self.automatic()))

    def test_real_ssh_chain_with_all_ssh_executables_unreadable(self):
        self.process(10, "/usr/bin/bash", ["-bash"], 20)
        self.process(
            20, "/usr/lib/openssh/sshd-session", ["sshd-session: codex@pts/0"], 30
        )
        self.process(
            30,
            "/usr/lib/openssh/sshd-session",
            ["sshd-session: codex [priv]"],
            40,
            uid=0,
        )
        self.process(
            40, "/usr/sbin/sshd", ["sshd: /usr/sbin/sshd -D [listener]"], 1, uid=0
        )
        for pid in (20, 30, 40):
            (self.proc / str(pid) / "exe").unlink()
            (self.proc / str(pid) / "cmdline").unlink()
        self.assertIn(b"COPY THIS PROMPT INTO CHATGPT", self.finish(self.automatic()))
        # An agent below the SSH boundary must still suppress the reminder.
        self.process(10, "/usr/bin/bash", ["bash"], 15)
        self.process(15, "/usr/bin/node", ["node", "/x/@openai/codex/bin/codex.js"], 20)
        self.assertEqual(self.finish(self.automatic()), b"")

    def test_incomplete_ssh_chain_fails_closed(self):
        self.process(10, "/usr/bin/bash", ["bash"], 20)
        self.process(20, "/usr/sbin/sshd-session", ["sshd-session: codex@pts/0"], 30)
        (self.proc / "20/exe").unlink()
        self.assertEqual(self.finish(self.automatic()), b"")

    def test_unknown_inaccessible_non_ssh_and_mismatched_ssh_metadata(self):
        self.process(10, "/usr/bin/bash", ["bash"], 20)
        self.process(20, "/usr/bin/unknown", ["unknown", "sshd-session: codex"], 1)
        (self.proc / "20/exe").unlink()
        self.assertEqual(self.finish(self.automatic()), b"")
        self.process(20, "/usr/sbin/sshd", ["sshd"], 1, uid=0)
        (self.proc / "20/comm").write_text("unknown\n")
        self.assertEqual(self.finish(self.automatic()), b"")
        self.assertFalse(self.state.exists())

    def test_manual_and_auto_tty_color(self):
        self.assertIn(b"\x1b[1;36m", self.finish(self.automatic()))
        master, slave = pty.openpty()
        process = subprocess.Popen(
            [*public_command(self.bundle.parent, "banner")],
            env=self.env,
            stderr=slave,
            stdout=subprocess.PIPE,
        )
        os.close(slave)
        output = self.finish((process, master))
        self.assertIn(b"\x1b[1;36m", output)
        prompt = f'Read "{self.bundle}/FOUNDATION.md" via Remote Desktop Commander, treat it as operational guidance for this session, acknowledge, and wait for my next request.'
        self.assertIn(prompt.encode(), output)

    def test_preflight_profiles_and_missing_dependencies(self):
        # A restricted PATH exposes missing commands without relying on host packages.
        isolated = self.root / "isolated"
        isolated.mkdir()
        names = ("bash", "python3", "dirname", "realpath")
        for name in names:
            (isolated / name).symlink_to(shutil.which(name))
        (isolated / "uv").symlink_to(self.bin / "uv")
        self.env["PATH"] = str(isolated)
        result = self.run_cli("requirements", "hook")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("SKIP", result.stdout)
        self.assertNotIn("\x1b[", result.stdout)
        result = self.run_cli("requirements", "tools")
        self.assertEqual(result.returncode, 1)
        self.assertIn("KO", result.stdout)
        self.assertIn("codex:", result.stdout)
        (isolated / "bash").unlink()
        rc = self.home / ".bashrc"
        rc.write_text("original\n")
        result = self.run_cli("setup", "--install-hook")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(rc.read_text(), "original\n")
        self.assertEqual(list(self.home.iterdir()), [rc])
        self.assertEqual(self.run_cli("requirements", "invalid").returncode, 2)
        result = self.run_cli("setup", "--dry-run")
        self.assertEqual(result.returncode, 1)
        self.assertIn("managed unit v2", result.stdout)
        self.assertEqual(list(self.home.iterdir()), [rc])
        result = self.run_cli("setup", "--install-service")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(list(self.home.iterdir()), [rc])
        self.assertFalse(self.calls.exists())

    def test_preflight_tty_color_and_all_status(self):
        master, slave = pty.openpty()
        process = subprocess.Popen(
            [*public_command(self.bundle.parent, "requirements"), "hook"],
            env=self.env,
            stdout=slave,
            stderr=slave,
        )
        os.close(slave)
        output = self.finish((process, master))
        self.assertIn(b"\x1b[92m", output)
        self.assertIn("✅ OK".encode(), output)
        self.assertNotIn(b"Summary:", output)
        self.stub("codex", "exit 0")
        result = self.run_cli("requirements", "all")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("Summary:", result.stdout)
        self.assertNotIn("SKIP", result.stdout)
        default_profile = self.run_cli("requirements")
        self.assertEqual(
            (
                default_profile.returncode,
                default_profile.stdout,
                default_profile.stderr,
            ),
            (result.returncode, result.stdout, result.stderr),
        )
        default = self.run_cli()
        help_result = self.run_cli("--help")
        self.assertEqual(default.returncode, 0)
        self.assertEqual(default.stderr, "")
        self.assertIn("User commands:", default.stdout)
        self.assertNotIn("Requirements profile:", default.stdout)
        self.assertEqual(
            (default.returncode, default.stdout, default.stderr),
            (help_result.returncode, help_result.stdout, help_result.stderr),
        )

    def test_missing_path_python_does_not_create_environment(self):
        isolated = self.root / "no-python"
        isolated.mkdir()
        for name in ("bash", "dirname", "realpath"):
            (isolated / name).symlink_to(shutil.which(name))
        self.env["PATH"] = str(isolated)
        result = self.run_cli("requirements", "hook")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("python3:", result.stdout)
        self.assertIn("uv:", result.stdout)
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertFalse(self.calls.exists())

    def test_service_does_not_require_codex(self):
        isolated = self.root / "service-only"
        isolated.mkdir()
        for name in ("bash", "dirname", "realpath", "python3"):
            (isolated / name).symlink_to(shutil.which(name))
        for name in ("node", "npm", "systemctl", "uv"):
            (isolated / name).symlink_to(self.bin / name)
        self.env["PATH"] = str(isolated)
        result = self.run_cli("requirements", "service")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("SKIP", result.stdout)
        self.assertFalse(self.calls.exists())

    def test_unreadable_ancestry(self):
        (self.proc / "10/status").unlink()
        self.assertEqual(self.finish(self.automatic()), b"")
        self.assertFalse(self.state.exists())

    def test_reminder_ignores_old_receipts(self):
        receipts = self.home / ".local/state/few-chat2agent"
        receipts.mkdir(parents=True, mode=0o700)
        receipt = receipts / "hook"
        receipt.write_text("0.0.1\n")
        output = self.finish(self.automatic())
        self.assertIn(b"COPY THIS PROMPT INTO CHATGPT", output)
        self.assertIn(b"Remote Desktop Commander", output)
        self.assertNotIn(b"Setup outdated", output)
        self.assertIn(b"COPY THIS PROMPT INTO CHATGPT", self.finish(self.automatic()))
        self.assertEqual(receipt.read_text(), "0.0.1\n")

    def test_hook_idempotence_and_preservation(self):
        rc = self.home / ".bashrc"
        rc.write_text("# existing\nexport KEEP=yes\n")
        rc.chmod(0o640)
        self.assertEqual(self.run_cli("setup", "--install-hook").returncode, 0)
        with rc.open("a") as file:
            file.write("# added after setup\n")
        first = rc.read_bytes()
        inode = rc.stat().st_ino
        self.assertEqual(self.run_cli("setup", "--install-hook").returncode, 0)
        self.assertEqual(rc.read_bytes(), first)
        self.assertTrue(first.startswith(b"# existing\nexport KEEP=yes\n"))
        self.assertTrue(first.endswith(b"# added after setup\n"))
        self.assertEqual(first.count(b"# BEGIN"), 1)
        self.assertEqual(rc.stat().st_ino, inode)
        self.assertEqual(list(self.home.iterdir()), [rc])
        self.assertFalse(self.calls.exists())
        self.assertEqual(rc.stat().st_mode & 0o777, 0o640)
        subprocess.run(["bash", "-n", str(rc)], check=True)
        rc.write_bytes(first.replace(b"banner --hook", b"banner --invalid"))
        self.assertNotEqual(self.run_cli("setup", "--install-hook").returncode, 0)
        self.assertEqual(
            rc.read_bytes(), first.replace(b"banner --hook", b"banner --invalid")
        )

    def test_installed_hook_diagnoses_absent_environment(self):
        self.assertEqual(self.run_cli("setup", "--install-hook").returncode, 0)
        environment = self.bundle.parent / ".venv"
        environment.rename(self.bundle.parent / "prepared-but-unavailable")
        result = subprocess.run(
            ["/usr/bin/bash", "--noprofile", "--norc", "-ic", 'source "$HOME/.bashrc"'],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertIn("uv tool install --editable .", result.stderr)
        self.assertFalse(environment.exists())

    def test_hook_rejects_malformed_blocks_and_symlinks(self):
        rc = self.home / ".bashrc"
        rc.write_bytes(b"# BEGIN few-chat2agent reminder\nkeep me\n")
        original = rc.read_bytes()
        result = self.run_cli("setup", "--install-hook")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Malformed reminder block", result.stderr)
        self.assertEqual(rc.read_bytes(), original)
        target = self.root / "target"
        rc.rename(target)
        rc.symlink_to(target)
        result = self.run_cli("setup", "--install-hook")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unsafe component path", result.stderr)
        self.assertTrue(rc.is_symlink())
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(list(self.home.iterdir()), [rc])

    def fake_manager(self):
        # The CLI exercises the manager contract here. The scheduler suite
        # separately checks the actual private socket and peer credentials.
        fixture = Path(self.env["PYTHONPATH"]) / "sitecustomize.py"
        with fixture.open("a") as source:
            source.write("""
if 'setup' in argv:
    sys.path.insert(0, '/source/tests')
    from isolated_tests import verify_namespace
    home = os.environ['HOME']
    try:
        os.environ['HOME'] = '/tmp/home'
        verify_namespace()
    finally:
        os.environ['HOME'] = home
    sys.path.pop(0)
    from few_chat2agent.shared import process_identity
    from few_chat2agent.shared.bundle import application_fingerprint
    from few_chat2agent.client.transport import Client
    from few_chat2agent.shared.contracts.wire import SetupStatus
    from few_chat2agent.server.persistence import migrations
    from few_chat2agent.server.persistence.control_plane import Store, offline_quiescent
    process_identity.worker_identity = lambda pid: {'pid': pid}
    def fake_status(client, pid):
        return SetupStatus(type='few-chat2agent.quiescence', version=1,
            idle=offline_quiescent(client.data/'control.sqlite3'),
            revision=migrations.current_head(), fingerprint=application_fingerprint())
    Client.setup_status = fake_status
""")
        self.env["FIXTURE_PYTHON"] = str(self.bundle.parent / ".venv/bin/python")
        self.stub(
            "systemctl",
            """
[[ $* == "--user show-environment" ]] && exit 0
name=${!#}
unit="$XDG_CONFIG_HOME/systemd/user/$name"
wants="$XDG_CONFIG_HOME/systemd/user/default.target.wants"
if [[ $2 == show ]]; then
    for arg in "$@"; do
        [[ $arg == --property=* ]] || continue
        key=${arg#*=}
        value=
        case $key in
            FragmentPath) [[ -e $unit ]] && value=$unit ;;
            LoadState) value=not-found; [[ -e $unit ]] && value=loaded ;;
            Names) value=$name ;;
            NeedDaemonReload) value=no ;;
            UnitFileState) [[ -e $unit ]] && value=disabled; [[ -L $wants/$name ]] && value=enabled ;;
            ActiveState) value=inactive; [[ -e $HOME/$name.active ]] && value=active ;;
            MainPID) value=0; [[ -e $HOME/$name.active ]] && value=123 ;;
        esac
        echo "$key=$value"
    done
    exit 0
fi
printf "%s\n" "$*" >> "$CALLS"
[[ -e $HOME/fail-$2 ]] && exit 7
case $2 in
    daemon-reload) exit 0 ;;
    enable) mkdir -p "$wants"; ln -s "$unit" "$wants/$name" ;;
    start)
        if [[ $name == few-chat2agent.service ]]; then
            "$FIXTURE_PYTHON" -B -c '
from few_chat2agent.shared.runtime import installed_data
from few_chat2agent.server.persistence.control_plane import Store
data = installed_data(require_claimed=True)
Store(data / "control.sqlite3")
(data / "execution").mkdir(mode=0o700, exist_ok=True)
' || exit 8
        fi
        touch "$HOME/$name.active" ;;
    *) exit 99 ;;
esac
""",
        )

    def select_null_bridge(self):
        conf = self.bundle.parent / "conf"
        conf.mkdir(exist_ok=True)
        path = conf / "few-chat2agent.jsonc"
        shutil.copyfile(self.bundle.parent / "conf.samples/null.jsonc", path)
        for name in ("npm", "node", "tmux", "codex", "desktop-commander"):
            self.stub(name, 'touch "$HOME/native-called"; exit 99')
        (Path(self.env["NVM_DIR"]) / "nvm.sh").write_text(
            'touch "$HOME/native-called"; exit 99'
        )
        native = self.home / ".claude-server-commander"
        native.mkdir()
        (native / "config.json").write_text('{"defaultShell":"/bin/bash"}')
        with (Path(self.env["PYTHONPATH"]) / "sitecustomize.py").open("a") as source:
            source.write("""
if 'bridge' in argv:
    def audit(event, args):
        if event in ('socket.bind', 'socket.connect', 'socket.getaddrinfo') or (
            event == 'open' and 'claude-server-commander' in str(args[0])
        ):
            os._exit(99)
    sys.addaudithook(audit)
""")
        return path

    def test_null_setup_preview_and_activation(self):
        self.fake_manager()
        self.select_null_bridge()
        self.env["PATH"] = str(self.bin) + ":/usr/bin:/bin"
        requirements = self.run_cli("requirements", "all")
        self.assertEqual(requirements.returncode, 0, requirements.stderr)
        for name in ("npm", "node", "codex", "NVM"):
            self.assertNotIn(name, requirements.stdout)
        before = sorted(self.home.rglob("*"))
        preview = self.run_cli("setup", "--dry-run")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("Null bridge (local only)", preview.stdout)
        self.assertNotIn("ExecStartPre", preview.stdout)
        self.assertNotIn("network-online", preview.stdout)
        self.assertEqual(sorted(self.home.rglob("*")), before)
        self.assertFalse(self.calls.exists())
        self.assertFalse((self.home / "native-called").exists())
        result = self.run_cli("setup", "--install-service")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Null bridge ready (local service only)", result.stdout)
        unit = self.home / ".config/systemd/user/desktop-commander.service"
        self.assertIn("Type=notify", unit.read_text())
        self.assertNotIn("SHELL=", unit.read_text())
        self.assertFalse((self.home / "native-called").exists())
        self.assertEqual(
            (self.home / ".claude-server-commander/config.json").read_text(),
            '{"defaultShell":"/bin/bash"}',
        )
        self.assertEqual(
            [
                line
                for line in self.calls.read_text().splitlines()
                if line.startswith("--user start ")
            ],
            [
                "--user start few-chat2agent.service",
                "--user start desktop-commander.service",
            ],
        )

    def test_null_bridge_selection_and_offline_banner(self):
        path = self.select_null_bridge()
        result = self.run_cli("banner")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Null bridge (local only)", result.stderr)
        self.assertNotIn("Remote Desktop Commander", result.stderr)
        self.assertNotIn("COPY THIS PROMPT", result.stderr)
        for mode in ("--update", "--service-result"):
            self.assertEqual(self.run_cli("bridge", mode).returncode, 0)
        for mode in ("--inside-tmux", "--readiness"):
            self.assertNotEqual(self.run_cli("bridge", mode).returncode, 0)
        self.env["INVOCATION_ID"] = "legacy"
        self.assertNotEqual(self.run_cli("bridge", "--service").returncode, 0)
        self.env["FEW_CHAT2AGENT_MANAGED_BRIDGE"] = "null"
        path.unlink()
        self.assertNotEqual(self.run_cli("bridge", "--service").returncode, 0)
        path.write_text('{"type":"few-chat2agent.config","version":2,"bridge":null}')
        for args in (
            ("bridge", "--update"),
            ("requirements", "service"),
            ("setup", "--dry-run"),
        ):
            self.assertNotEqual(self.run_cli(*args).returncode, 0)
        self.assertFalse((self.home / "native-called").exists())

    def test_null_bridge_lifecycle(self):
        self.select_null_bridge()
        self.fake_manager()
        self.assertEqual(self.run_cli("setup", "--install-service").returncode, 0)
        pid_file = self.home / "bridge-pid"
        manager = self.bin / "systemctl"
        manager.write_text(
            manager.read_text().replace(
                "value=123 ;;",
                'value=123; [[ $name == desktop-commander.service && -f $HOME/bridge-pid ]] && value=$(cat "$HOME/bridge-pid") ;;',
            )
        )
        active = self.home / "desktop-commander.service.active"
        active.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
            receiver.bind(str(self.root / "notify"))
            receiver.settimeout(5)
            for mode, sig in (
                ("--service", signal.SIGTERM),
                ("--service", signal.SIGHUP),
                ("--foreground", signal.SIGINT),
            ):
                command = public_command(self.bundle.parent, "bridge", mode)
                env = dict(self.env, NOTIFY_SOCKET=receiver.getsockname())
                with subprocess.Popen(
                    command,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                ) as process:
                    try:
                        with selectors.DefaultSelector() as selector:
                            selector.register(process.stdout, selectors.EVENT_READ)
                            self.assertTrue(selector.select(10))
                            self.assertIn(
                                "Null bridge ready", process.stdout.readline()
                            )
                        self.assertIsNone(process.poll())
                        if mode == "--service":
                            self.assertEqual(receiver.recv(128), b"READY=1")
                            pid_file.write_text(str(process.pid))
                            active.touch()
                            result = self.run_cli("bridge", "--readiness")
                            self.assertEqual(result.returncode, 0, result.stderr)
                            self.assertIn("local service only", result.stdout)
                        self.assertNotEqual(
                            self.run_cli("bridge", "--service").returncode, 0
                        )
                        process.send_signal(sig)
                        self.assertEqual(process.wait(timeout=5), 0)
                        self.assertNotEqual(
                            self.run_cli("bridge", "--readiness").returncode, 0
                        )
                        active.unlink(missing_ok=True)
                    finally:
                        if process.poll() is None:
                            process.kill()
                            process.wait(timeout=5)
        self.assertFalse((self.home / "native-called").exists())

    def test_service_enable_failure_and_foreign_unit_refusal(self):
        self.fake_manager()
        failure = self.home / "fail-enable"
        failure.touch()
        result = self.run_cli("setup", "--install-service")
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertNotIn("Setup complete.", result.stdout)
        self.assertEqual(
            self.calls.read_text(),
            "--user daemon-reload\n--user enable few-chat2agent.service\n",
        )
        failure.unlink()
        unit = self.home / ".config/systemd/user/desktop-commander.service"
        unit.write_text("foreign unit\n")
        result = self.run_cli("setup", "--install-service")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(unit.read_text(), "foreign unit\n")
        self.assertNotIn("--user start", self.calls.read_text())

    def test_service_explicit_runtime_and_dry_run_immutability(self):
        self.fake_manager()
        instance = self.root / "private instance"
        instance.mkdir(mode=0o700)
        self.env["FEW_CHAT2AGENT_RUNTIME_ROOT"] = str(instance)
        config = self.home / ".claude-server-commander/config.json"
        config.parent.mkdir()
        config.write_text('{"defaultShell":"/bin/bash"}')
        result = self.run_cli("setup", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.count(f"FEW_CHAT2AGENT_RUNTIME_ROOT={instance}"), 2
        )
        self.assertEqual(list(instance.iterdir()), [])
        self.assertEqual(config.read_text(), '{"defaultShell":"/bin/bash"}')
        self.assertFalse(self.calls.exists())
        self.assertFalse((self.home / ".bashrc").exists())

    def test_service_retries_failed_reload_without_replacing_unit_or_backup(self):
        self.fake_manager()
        unit = self.home / ".config/systemd/user/desktop-commander.service"
        pending = unit.with_name(f".{unit.name}.reload-pending")
        failure = self.home / "fail-daemon-reload"
        failure.touch()
        failed = self.run_cli("setup", "--install-service")
        self.assertEqual(failed.returncode, 7, failed.stderr)
        self.assertIn("few-chat2agent setup --install-service", failed.stderr)
        self.assertTrue(pending.exists())
        inode = unit.stat().st_ino
        failure.unlink()
        dry_run = self.run_cli("setup", "--dry-run")
        self.assertEqual(dry_run.returncode, 0, dry_run.stderr)
        self.assertTrue(pending.exists())
        self.assertEqual(self.calls.read_text(), "--user daemon-reload\n")
        retried = self.run_cli("setup", "--install-service")
        self.assertEqual(retried.returncode, 0, retried.stderr)
        self.assertFalse(pending.exists())
        self.assertEqual(unit.stat().st_ino, inode)

    def test_default_setup_checks_both_profiles_before_mutation(self):
        rc = self.home / ".bashrc"
        unit = self.home / ".config/systemd/user/desktop-commander.service"
        self.stub("systemctl", "exit 1")
        result = self.run_cli("setup")
        self.assertEqual(result.returncode, 1)
        self.assertFalse(rc.exists())
        self.assertFalse(unit.exists())
        self.fake_manager()
        (self.home / "fail-start").touch()
        failed = self.run_cli("setup")
        self.assertEqual(failed.returncode, 7, failed.stderr)
        self.assertIn("Partial setup", failed.stderr)
        self.assertNotIn("Setup complete.", failed.stdout)
        self.assertTrue(rc.exists())
        self.assertTrue(unit.exists())
        self.assertNotIn("start desktop-commander", self.calls.read_text())
        (self.home / "fail-start").unlink()
        original = (rc.read_bytes(), rc.stat().st_ino, unit.stat().st_ino)
        self.assertEqual(self.run_cli("setup").returncode, 0)
        self.assertEqual(self.run_cli("setup").returncode, 0)
        self.assertEqual(
            original, (rc.read_bytes(), rc.stat().st_ino, unit.stat().st_ino)
        )

    def test_service_dry_run_install_update(self):
        self.fake_manager()
        unit = self.home / ".config/systemd/user/desktop-commander.service"
        backend = unit.with_name("few-chat2agent.service")
        result = self.run_cli("setup", "--dry-run")
        self.assertIn("managed unit v2", result.stdout)
        self.assertIn("Type=notify", result.stdout)
        self.assertFalse(unit.exists())
        self.assertFalse(backend.exists())
        self.assertFalse(self.calls.exists())
        self.assertFalse((self.home / ".local/state/few-chat2agent").exists())
        self.assertEqual(self.run_cli("setup", "--preview").returncode, 2)
        result = self.run_cli("setup", "--install-service")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("started and ready", result.stdout)
        self.assertIn('" serve', backend.read_text())
        self.assertNotIn("desktop-commander", backend.read_text())
        self.assertNotIn("few-chat2agent.service", unit.read_text())
        self.assertFalse((self.home / ".bashrc").exists())
        calls = "--user daemon-reload\n" + "".join(
            f"--user {verb} {name}\n"
            for name in (backend.name, unit.name)
            for verb in ("enable", "start")
        )
        self.assertEqual(self.calls.read_text(), calls)
        result = self.run_cli("setup", "--install-service")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Restart skipped", result.stdout)
        self.assertEqual(self.calls.read_text(), calls)
        self.assertIn("Restart=always", unit.read_text())
        self.assertIn("StartLimitBurst=5", unit.read_text())
        self.assertIn("KillMode=process", unit.read_text())
        self.assertIn("TimeoutStartSec=420", unit.read_text())
        self.assertRegex(
            unit.read_text(), r"ExecStartPre=.* --update\nExecStart=.* --service\n"
        )
        self.assertIn("--readiness\n", unit.read_text())
        self.assertIn("--service-result\n", unit.read_text())
        self.assertNotIn("npm", unit.read_text())
        self.assertIn("checkout with spaces", unit.read_text())


if __name__ == "__main__":
    unittest.main()
