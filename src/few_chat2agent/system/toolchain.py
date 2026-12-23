"""Import the environment produced by a Bash toolchain fragment."""

import os
import subprocess


def load_environment(script):
    data = subprocess.check_output(
        [
            "/bin/bash",
            "-c",
            'source "$1" >&2 && exec /usr/bin/env -0',
            "few-chat2agent",
            str(script),
        ]
    )
    environment = dict(
        os.fsdecode(item).split("=", 1) for item in data.split(b"\0") if item
    )
    for name in ("PWD", "OLDPWD"):
        if name in os.environ:
            environment[name] = os.environ[name]
        else:
            environment.pop(name, None)
    os.environ.clear()
    os.environ.update(environment)
