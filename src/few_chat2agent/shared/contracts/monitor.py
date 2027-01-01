"""Read-only monitor snapshot values."""

from dataclasses import dataclass, field

from few_chat2agent.shared.contracts.quota import (
    Availability,
    conclude,
    remaining_percent,
    rows,
)

TTL = 86400


@dataclass(frozen=True)
class TaskView:
    project: str
    label: str
    mode: str
    started: float | None
    finished: float | None
    status: str
    prompt: str | None = field(default=None, compare=False)
    prompt_unavailable: bool = field(default=False, compare=False)


@dataclass(frozen=True)
class BatchView:
    id: str
    projects: str
    current: int
    done: int
    maximum: int
    status: str | None
    updated: float | None
    finished: float | None = None
    prompt: str | None = field(default=None, compare=False)
    prompt_unavailable: bool = field(default=False, compare=False)
    submitted: float | None = field(default=None, compare=False)
    pending: int | None = field(default=None, compare=False)
    unknown: int | None = field(default=None, compare=False)
    accepted: int | None = field(default=None, compare=False)


@dataclass(frozen=True)
class QuotaView:
    rows: tuple[str, ...] = ()
    title: tuple[str, ...] = ()
    engine: str = ""
    status: Availability = Availability.UNAVAILABLE


@dataclass(frozen=True)
class Snapshot:
    tasks: tuple[TaskView, ...]
    batches: tuple[BatchView, ...]
    errors: tuple[str, ...]
    quota: QuotaView = QuotaView()
    active_count: int | None = 0


def format_quota(observation, now, engine):
    observation = conclude(observation, now)
    if observation.status == Availability.UNAVAILABLE:
        return QuotaView()
    title = tuple(
        f"{window.title_icon}{remaining_percent(window.used)}%"
        for window in observation.windows
        if window.title_icon and window.used is not None
    )
    heading, *windows = rows(
        observation, now, historical=True, freshness=False, age_units=1
    )
    return QuotaView(
        (f"⏳ {heading}", *windows),
        title,
        engine,
        observation.status,
    )
