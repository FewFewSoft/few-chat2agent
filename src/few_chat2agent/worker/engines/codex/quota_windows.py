"""Validate Codex quota windows independently of plan and slot ordering."""

import math


def parse_windows(limits, stamp):
    if not isinstance(limits, dict):
        return None
    windows = {}
    for key in ("primary", "secondary"):
        window = limits.get(key)
        if window is None:
            continue
        if not isinstance(window, dict):
            return None
        minutes = window.get("window_minutes")
        used = window.get("used_percent")
        reset = window.get("resets_at")
        if (
            type(minutes) is not int
            or minutes <= 0
            or type(used) not in (int, float)
            or not 0 <= used <= 100
            or type(reset) not in (int, float)
            or not stamp < reset
        ):
            return None
        try:
            if not math.isfinite(reset) or reset - stamp > minutes * 60:
                return None
        except OverflowError:
            return None
        if minutes in windows and windows[minutes] != (used, reset):
            return None
        windows[minutes] = (used, reset)
    return windows or None
