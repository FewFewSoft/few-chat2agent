"""Serialize execution admission and launch across processes."""

import fcntl
from contextlib import contextmanager

from few_chat2agent.shared import runtime_storage


@contextmanager
def gate(directory):
    # The supervisor holds this lock across the final authorization and Popen.
    # Never wait for it inside a database transaction.
    with runtime_storage.directory(directory) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
