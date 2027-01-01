"""Exclude dispatch and new work during a verified uninstall."""

import fcntl
from contextlib import contextmanager

from few_chat2agent.shared import runtime_storage


@contextmanager
def admission(directory):
    """Exclude dispatch and new work during a verified uninstall."""
    with runtime_storage.directory(directory) as fd:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield
