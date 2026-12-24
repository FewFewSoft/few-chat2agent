"""Schedule an interruptible wait using confirmed quota evidence."""

import math
import shlex
import time
from datetime import datetime

from few_chat2agent.coordination import task_registry
from few_chat2agent.integrations.codex.quota_evidence import QuotaReset as QuotaReset
from few_chat2agent.integrations.codex.quota_evidence import (
    capture_evidence as capture_evidence,
)
from few_chat2agent.integrations.codex.quota_evidence import quota_reset as quota_reset
from few_chat2agent.integrations.codex.quota_evidence import recovery as recovery
from few_chat2agent.notifications.duration import format_duration
from few_chat2agent.system.bundle import public_command

CONTINUATION = (
    b"Continue the previous task in this session after the quota interruption. "
    b"Inspect current state and previous partial effects before acting. "
    b"Avoid repeating completed work or side effects, and finish the remaining work.\n"
)


def broadcast_interval(remaining):
    for threshold, interval in (
        (86400, 43200),
        (21600, 10800),
        (7200, 3600),
        (3600, 1800),
        (1800, 600),
    ):
        if remaining > threshold:
            return interval
    return 300


def wait(token, reset, cancelled, notify, prepare, *, clock=None):
    clock = time if clock is None else clock
    deadline = reset.deadline + 60
    command = shlex.join(public_command("cancel-quota-wait", token))

    # Only the cancellation/claim marker is stored in the registry. The
    # deadline and recovery evidence live exclusively in this worker.
    def broadcast(remaining):
        countdown = format_duration(max(0, math.ceil(remaining)))
        notify(
            f"Waiting for Codex {reset.label} quota | task: {token} | {countdown} remaining"
            f" | resume at {datetime.fromtimestamp(deadline).astimezone().isoformat(timespec='seconds')}"
            f" | cancel: {command}",
            "WAIT",
            0,
        )

    task_registry.begin_quota_wait(token)
    claimed = False
    try:
        broadcast(deadline - clock.time())
        last_broadcast = clock.monotonic()
        while not cancelled():
            phase = task_registry.quota_wait(token)
            if phase != "waiting":
                return phase
            remaining = deadline - clock.time()
            if remaining <= 0:
                try:
                    prepare()
                except (OSError, ValueError):
                    if task_registry.quota_wait(token) == "cancelled":
                        return "cancelled"
                    raise
                if cancelled():
                    return None
                # The registry lock linearizes cancellation and launch.
                phase = task_registry.quota_wait(token, claim=True)
                claimed = True
                return phase
            now = clock.monotonic()
            if now - last_broadcast >= broadcast_interval(remaining):
                broadcast(remaining)
                last_broadcast = clock.monotonic()
            clock.sleep(min(1, remaining))
    finally:
        if not claimed:
            task_registry.quota_wait(token, claim=True)
    return None
