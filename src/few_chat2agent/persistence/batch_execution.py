"""Presentation timestamps for the last actual execution of a batch."""
import math
import time

from few_chat2agent.persistence.json_records import read_json, read_text, write_state


FILENAME = "execution.json"


def read_execution(directory):
    try:
        record = read_json(read_text(directory / FILENAME, limit=1024, private=True))
    except FileNotFoundError:
        return None
    if (
        not isinstance(record, dict)
        or set(record) != {"type", "version", "batch_id", "started_at", "finished_at"}
        or record["type"] != "few-chat2agent.batch-execution"
        or type(record["version"]) is not int
        or record["version"] != 1
        or record["batch_id"] != directory.name
        or not valid_timestamp(record["started_at"])
        or record["finished_at"] is not None
        and not valid_timestamp(record["finished_at"])
    ):
        raise ValueError("Invalid batch execution timestamps")
    return record


def valid_timestamp(value):
    return (
        type(value) in (float, int)
        and 0 <= value <= 1e12
        and math.isfinite(value)
    )


def begin(directory):
    # The supervisor already holds the batch lease. Clear the previous finish
    # durably before any new work, so a crash cannot look like the prior finish.
    read_execution(directory)
    record = dict(
        type="few-chat2agent.batch-execution",
        version=1,
        batch_id=directory.name,
        started_at=time.time(),
        finished_at=None,
    )
    write_state(directory / FILENAME, record, replace=True)
    return record


def finish(directory, started):
    if read_execution(directory) != started:
        raise ValueError("Batch execution timestamps changed")
    write_state(
        directory / FILENAME,
        dict(started, finished_at=time.time()),
        replace=True,
    )
