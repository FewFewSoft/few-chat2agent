"""PID identity checks and escalation against a supervisor's descendants."""

import errno
import os
import signal
from pathlib import Path

from few_chat2agent.shared.pidfd import pidfd_open, pidfd_signal
from few_chat2agent.worker.engines import handoff_config


def process_stat(pid) -> tuple[int, str, str] | None:
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return int(fields[1]), fields[19], fields[0]
    except (FileNotFoundError, ProcessLookupError):
        return None


def signal_tree(number, *, exclude=(), sent):
    """Signal verified descendants of this dedicated single-threaded subreaper.

    An escaped orphan is adopted by this supervisor. Open the pidfd before
    rechecking the procfs identity and parent, then signal only via the fd.
    Repeat from the supervisor on each pass to pick up concurrent forks.
    """
    parent = os.getpid()
    pending: list[tuple[int, tuple[tuple[int, tuple[int, str]], ...]]] = [(parent, ())]
    visited = {parent, *exclude}
    live = False
    while pending:
        owner, ancestry = pending.pop()
        try:
            threads = list(Path(f"/proc/{owner}/task").iterdir())
        except (FileNotFoundError, ProcessLookupError):
            continue
        children = set()
        for thread in threads:
            try:
                children.update((thread / "children").read_text().split())
            except (FileNotFoundError, ProcessLookupError):
                continue
        for pid in sorted(map(int, children)):
            if pid in visited:
                continue
            before = process_stat(pid)
            if before is None or before[0] != owner:
                continue
            try:
                fd = pidfd_open(pid)
            except ProcessLookupError:
                continue
            try:
                current = process_stat(pid)
                if current is None or current[:2] != before[:2]:
                    continue
                if any(
                    (observed := process_stat(ancestor)) is None
                    or observed[:2] != stamp
                    for ancestor, stamp in ancestry
                ):
                    continue
                visited.add(pid)
                pending.append((pid, (*ancestry, (pid, current[:2]))))
                if current[2] in ("Z", "X"):
                    continue
                live = True
                identity = pid, current[1]
                if identity not in sent:
                    try:
                        pidfd_signal(fd, number)
                    except OSError as error:
                        if error.errno != errno.ESRCH:
                            raise
                    sent.add(identity)
            finally:
                os.close(fd)
    return live


class Escalation:
    def __init__(self, settings=None):
        try:
            fd = pidfd_open(os.getpid())
            try:
                pidfd_signal(fd, 0)
            finally:
                os.close(fd)
        except (AttributeError, OSError) as error:
            raise ValueError(
                "Emergency cancellation requires Linux pidfd support"
            ) from error
        settings = settings if settings is not None else handoff_config.load()
        self.interrupt_grace = settings.cancellation.sigint_timeout_seconds
        self.terminate_grace = settings.cancellation.sigterm_timeout_seconds
        self.started = None
        self.phase = None
        self.sent = set()

    def step(self, now, *, exclude=()):
        if self.started is None:
            self.started = now
        elapsed = now - self.started
        phase = self.phase
        if phase is None:
            phase = signal.SIGINT
        elif phase == signal.SIGINT and elapsed >= self.interrupt_grace:
            phase = signal.SIGTERM
        elif (
            phase == signal.SIGTERM
            and elapsed >= self.interrupt_grace + self.terminate_grace
        ):
            phase = signal.SIGKILL
        if phase != self.phase:
            self.phase = phase
            self.sent.clear()
        return signal_tree(phase, exclude=exclude, sent=self.sent)

    def expired(self, now, settle):
        return (
            now - self.started >= self.interrupt_grace + self.terminate_grace + settle
        )
