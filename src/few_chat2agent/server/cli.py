"""Foreground service command."""

import argparse
import shlex

from few_chat2agent.shared import bundle


def main(command, args, description):
    parser = argparse.ArgumentParser(prog=shlex.join(bundle.public_command(command)))
    parser.description = description + "."
    parser.parse_args(args)
    from few_chat2agent.server.service import main as serve

    return serve()
