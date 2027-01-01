"""Explicit backend selection. Codex is the default provider."""

import re

CODEX = "codex"
NULL = "null"
DEFAULT = CODEX
RESERVED = frozenset(
    {"cancelled", "busy", "unknown", "infrastructure_error", "tmux", "manual"}
)
AVAILABLE = frozenset({CODEX, NULL})


def validate_backend(value):
    if (
        not isinstance(value, str)
        or value not in AVAILABLE
        or value in RESERVED
        or not re.fullmatch(r"[a-z][a-z0-9_-]*", value)
    ):
        raise ValueError("Unknown or invalid execution backend")
    return value


def resolve_backend(configured, batch=None, task=None):
    selected = validate_backend(configured)
    for override in (batch, task):
        if override is not None:
            selected = validate_backend(override)
    return selected
