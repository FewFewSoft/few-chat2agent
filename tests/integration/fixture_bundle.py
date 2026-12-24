"""Copy the prepared editable package and convention resources inside a verified namespace."""

import json
import shutil
from pathlib import Path

from isolated_tests import require_isolation

SOURCE = Path("/source")


def prepare_bundle(root):
    require_isolation()
    root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SOURCE / "convention", root / "convention")
    shutil.copytree(SOURCE / "src", root / "src")
    shutil.copytree(SOURCE / "conf.samples", root / "conf.samples")
    shutil.copytree(SOURCE / ".venv", root / ".venv", symlinks=True)
    for name in ("pyproject.toml", "uv.lock", "LICENSE"):
        shutil.copyfile(SOURCE / name, root / name)
    for metadata in (root / ".venv/lib").glob(
        "python*/site-packages/few_chat2agent-*.dist-info/direct_url.json"
    ):
        metadata.write_text(
            json.dumps({"url": root.as_uri(), "dir_info": {"editable": True}})
        )
    # The private uv editable installation was built against /source. Relocate
    # its import path along with direct_url when cloning the synthetic fixture.
    for link in (root / ".venv/lib").glob("python*/site-packages/*.pth"):
        if link.read_text().strip() == str(SOURCE / "src"):
            link.write_text(str(root / "src") + "\n")
    tool_bin = root / "tool-bin"
    tool_bin.mkdir()
    executable = root / ".venv/bin/few-chat2agent"
    command = tool_bin / executable.name
    command.symlink_to(executable)
    (root / ".venv/uv-receipt.toml").write_text(
        '[tool]\nrequirements = [{ name = "few-chat2agent", editable = '
        + json.dumps(str(root))
        + ' }]\nentrypoints = [{ name = "few-chat2agent", install-path = '
        + json.dumps(str(command))
        + " }]\n"
    )
    return root


def public_command(root, *args):
    return [str(root / ".venv/bin/few-chat2agent"), *args]
