"""Canonical job bytes for the service and supervisor binding."""

import json


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False).encode()
