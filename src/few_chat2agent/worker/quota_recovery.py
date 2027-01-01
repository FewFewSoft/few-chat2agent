"""Schedule an interruptible wait using confirmed quota evidence."""

from datetime import datetime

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


def valid_deadline(deadline):
    if type(deadline) not in (int, float) or not deadline > 0:
        return False
    try:
        datetime.fromtimestamp(deadline + 60).astimezone()
    except (ValueError, OverflowError, OSError):
        return False
    return True
