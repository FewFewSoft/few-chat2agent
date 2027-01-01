"""Reporting data only. Recovery requires separate attempt-local evidence."""

from dataclasses import dataclass, replace
from enum import StrEnum
from math import ceil

from few_chat2agent.shared.config.backends import CODEX, validate_backend
from few_chat2agent.shared.notifications.duration import format_duration


def cache_stem(identifier):
    validate_backend(identifier)
    return "quota" if identifier == CODEX else f"quota-{identifier}"


@dataclass(frozen=True)
class RecoveryReset:
    """Verified refusal evidence, independent of reporting observations."""

    deadline: float
    label: str


class Availability(StrEnum):
    ABSENT = "Not implemented"
    UNAVAILABLE = "Unavailable"
    STALE = "Stale"
    AVAILABLE = "Available"


@dataclass(frozen=True)
class Window:
    id: str
    label: str
    used: float | None = None
    reset: float | None = None
    title_icon: str | None = None


@dataclass(frozen=True)
class Observation:
    status: Availability
    windows: tuple[Window, ...] = ()
    stamp: float | None = None
    expired: bool = False
    stale_at: float | None = None


def valid_timestamp(value):
    return type(value) in (int, float) and 0 < value < float("inf")


def conclude(observation, now):
    """Check reporting data at display time, preserving provider order and freshness."""
    unavailable = Observation(Availability.UNAVAILABLE)
    if not isinstance(observation, Observation):
        return unavailable
    # Only the caller knows whether the engine declares QUOTA.
    if (
        observation.status is not Availability.AVAILABLE
        and observation.status is not Availability.STALE
    ):
        return unavailable
    stamp = observation.stamp
    if stamp is not None and (not valid_timestamp(stamp) or stamp > now):
        return unavailable
    if not isinstance(observation.windows, tuple) or not observation.windows:
        return unavailable
    if observation.stale_at is not None and not valid_timestamp(observation.stale_at):
        return unavailable
    ids = set()
    if type(observation.expired) is not bool:
        return unavailable
    expired = observation.expired
    for window in observation.windows:
        if not isinstance(window, Window) or not all(
            isinstance(value, str) and value.strip() and value.isprintable()
            for value in (window.id, window.label)
        ):
            return unavailable
        if window.title_icon is not None and not (
            isinstance(window.title_icon, str) and window.title_icon.isprintable()
        ):
            return unavailable
        if window.id in ids:
            return unavailable
        ids.add(window.id)
        if window.used is not None and (
            type(window.used) not in (int, float) or not 0 <= window.used <= 100
        ):
            return unavailable
        reset = window.reset
        if reset is not None:
            if not valid_timestamp(reset):
                return unavailable
            if stamp is not None and reset <= stamp:
                return unavailable
            expired = expired or reset <= now
    if expired:
        return replace(observation, status=Availability.STALE, expired=True)
    if observation.stale_at is not None and now >= observation.stale_at:
        return replace(observation, status=Availability.STALE)
    return observation


def remaining_percent(used):
    return f"{100 - used:.2f}".rstrip("0").rstrip(".")


def rows(observation, now, *, historical=False, freshness=True, age_units=2):
    if observation.status in (Availability.ABSENT, Availability.UNAVAILABLE):
        return (observation.status.value,)
    heading = "Usage snapshot"
    if observation.stamp is not None:
        heading += f": {format_duration(int(now - observation.stamp), max_units=age_units)} ago"
    if observation.status == Availability.STALE:
        if freshness:
            heading += " (expired)" if observation.expired else " (stale)"
        if not historical:
            return (heading,)
        if freshness:
            heading += " · last known"
    lines = [heading]
    for window in observation.windows:
        parts = []
        if window.used is not None:
            parts.append(f"{remaining_percent(window.used)}% remaining")
        if window.reset is not None:
            parts.append(
                f"resets in {format_duration(ceil(window.reset - now))}"
                if window.reset > now
                else "reset elapsed"
            )
        lines.append(window.label + ": " + (" · ".join(parts) or "Unavailable"))
    return tuple(lines)
