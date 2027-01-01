"""Read the service's monitor snapshot over the local API."""

from few_chat2agent.shared.contracts.monitor import (
    BatchView,
    QuotaView,
    Snapshot,
    TaskView,
)
from few_chat2agent.shared.contracts.quota import Availability


def snapshot():
    from few_chat2agent.client.transport import Client, ClientError

    try:
        data = Client().read("/v1/monitor").model_dump()
        if data["type"] != "few-chat2agent.monitor" or data["version"] != 2:
            raise ValueError("Incompatible monitor snapshot")
        quota = data["quota"]
        return Snapshot(
            tuple(TaskView(**item) for item in data["tasks"]),
            tuple(BatchView(**item) for item in data["batches"]),
            tuple(data["errors"]),
            QuotaView(
                tuple(quota["rows"]),
                tuple(quota["title"]),
                quota["engine"],
                Availability(quota["status"]),
            ),
            data["active_count"],
        )
    except (ClientError, ValueError, TypeError, KeyError):
        return Snapshot((), (), ("Control plane unavailable",), active_count=None)
