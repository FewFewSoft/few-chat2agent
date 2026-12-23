"""Prepare the Codex toolchain from its packaged shell resource."""

from pathlib import Path

from few_chat2agent.system.toolchain import load_environment


def load_toolchain():
    load_environment(Path(__file__).resolve().with_name("env.sh"))
