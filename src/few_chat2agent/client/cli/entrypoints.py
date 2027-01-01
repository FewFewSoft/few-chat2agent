"""Deferred entry points for the public client commands."""

import argparse
import shlex

from few_chat2agent.shared import bundle


def banner(command, args, description):
    parser = argparse.ArgumentParser(
        prog=shlex.join(bundle.public_command(command)),
        description=description + ".",
        allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    from few_chat2agent.client import banner

    parser.epilog = (
        "Show the online or offline model catalog and both user service states.\n"
        "During startup or shutdown, the banner prints a journal command for the affected unit."
    )

    parser.add_argument(
        "--hook",
        action="store_true",
        help="Display only in eligible interactive shells",
    )
    return banner.main(hook=parser.parse_args(args).hook)


def agent(command, args, description):
    from few_chat2agent.client.cli import control

    return control.main(command, args)


def run(command, args, description):
    from few_chat2agent.client.cli import run

    return run.main(args)


def batch(command, args, description):
    from few_chat2agent.client.cli import batch

    return batch.main(args)


def tasks(command, args, description):
    from few_chat2agent.client.cli import tasks

    return tasks.main(args)


def monitor(command, args, description):
    from few_chat2agent.client.cli import monitor

    return monitor.main(args)


def models(command, args, description):
    from few_chat2agent.client.cli import models

    return models.main(args, description)


def notify(command, args, description):
    from few_chat2agent.client.cli import task_registry_cli

    return task_registry_cli.main(args)


def cancel_quota_wait(command, args, description):
    from few_chat2agent.client.cli import task_registry_cli

    return task_registry_cli.main(args, cancel=True)
