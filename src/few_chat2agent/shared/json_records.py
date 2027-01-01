"""Bounded reads and duplicate-key rejection for JSON inputs."""

import json
import os
import stat


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate manifest key: {key}")
        result[key] = value
    return result


def read_json(raw):
    try:
        return json.loads(raw, object_pairs_hook=unique_object)
    except RecursionError as error:
        raise ValueError("Batch JSON nesting is too deep") from error


def read_text(path, *, limit, private=False):
    flags = os.O_RDONLY | os.O_NONBLOCK
    if private:
        flags |= os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Expected a regular file")
        if private and (
            info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise ValueError("Unsafe private file")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Batch input exceeds size limit")
    return data.decode("utf-8")
