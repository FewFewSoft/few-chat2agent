"""Validate the conversation scope supplied to local commands."""

import os
import re

SCOPE_ENV = "FEW_CHAT2AGENT_CONVERSATION"
ID = r"[0-9a-f]{32}"


def conversation():
    scope = os.environ.get(SCOPE_ENV)
    if scope is not None and not re.fullmatch(ID, scope):
        raise ValueError(f"{SCOPE_ENV} must be a 32-character lowercase hexadecimal ID")
    return scope
