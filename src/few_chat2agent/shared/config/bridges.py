"""Installation policy independent of task execution backends."""

DESKTOP = "desktop-commander"
NULL = "null"


def validate_bridge(value):
    if not isinstance(value, str) or value not in (DESKTOP, NULL):
        raise ValueError("Invalid bridge: expected desktop-commander or null")
    return value
