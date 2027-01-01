"""Canonical session identity for service-owned leases."""

import re


def session_id(value):
    if isinstance(value, str) and re.fullmatch(
        r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value
    ):
        return value
    return None
