"""Common cancellation interface for engine launch admission."""

from abc import ABC, abstractmethod
from contextlib import nullcontext


class LaunchCancellation(ABC):
    @abstractmethod
    def admission(self):
        """Hold the admission lock while checking cancellation and launching."""


def launch_gate(cancelled):
    if isinstance(cancelled, LaunchCancellation):
        return cancelled.admission()
    return nullcontext(not cancelled())
