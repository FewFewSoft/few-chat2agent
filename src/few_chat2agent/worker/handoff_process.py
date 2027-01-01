"""Supervise process groups and adopted children on Linux."""

import ctypes
import os
import signal
import time
from contextlib import contextmanager
from pathlib import Path

CAPTURE_GRACE = 2
POLL_INTERVAL = 0.03
SIGNAL_GRACE = 0.75
DESCENDANT_GRACE = 3
HANDLED_SIGNALS = (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)


@contextmanager
def handled_signals():
    received = []

    def remember(number, _frame):
        if not received:
            received.append(number)

    previous = {number: signal.signal(number, remember) for number in HANDLED_SIGNALS}
    try:
        yield lambda: received[0] if received else 0
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def send_group(pid, number):
    try:
        os.killpg(pid, number)
    except ProcessLookupError:
        return False
    return True


def enable_subreaper():
    # Linux PR_SET_CHILD_SUBREAPER. Orphans, including setsid descendants, are
    # adopted here instead of escaping observation when their parents exit.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    signal.signal(signal.SIGCHLD, signal.SIG_DFL)


def descendants_quiescent(cancelled=None):
    deadline = time.monotonic() + DESCENDANT_GRACE
    final_reaps = 256
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return True
        now = time.monotonic()
        if (
            cancelled is not None
            and getattr(cancelled, "escalation", None) is not None
            and cancelled.requested()
        ):
            escalation = cancelled.escalation
            escalation.step(now)
            if escalation.expired(now, DESCENDANT_GRACE):
                return False
            deadline = max(
                deadline,
                escalation.started
                + escalation.interrupt_grace
                + escalation.terminate_grace
                + DESCENDANT_GRACE,
            )
        remaining = deadline - now
        if not pid:
            if remaining <= 0:
                return False
            time.sleep(min(POLL_INTERVAL, remaining))
        elif remaining <= 0:
            # Drain children already waitable at the deadline, without allowing
            # an unlimited stream of newly orphaned zombies to extend the wait.
            final_reaps -= 1
            if not final_reaps:
                return False


def child_snapshot():
    """Diagnostics only. Procfs observations never authorize fence removal."""
    parent = os.getpid()
    observed = []
    try:
        children = Path(f"/proc/self/task/{parent}/children").read_text().split()
    except OSError:
        return observed
    for pid in children[:16]:
        try:
            line = Path(f"/proc/{int(pid)}/stat").read_text()
            name, fields = line.rsplit(")", 1)
            state, ppid, _, session, *_ = fields.split()
            if int(ppid) == parent:
                name = name.split("(", 1)[1].encode("unicode_escape").decode("ascii")
                observed.append(f"{pid}:{name} state={state} sid={session}")
        except (OSError, ValueError, IndexError):
            continue
    return observed
