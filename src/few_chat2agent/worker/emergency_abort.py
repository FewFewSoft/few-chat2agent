"""Cooperative cancellation and launch serialization for the task manager."""

import signal

from few_chat2agent.shared.launch_gate import LaunchCancellation
from few_chat2agent.worker.signal_tree import Escalation


class Cancellation(LaunchCancellation):
    """Combine local signals with cancellation confirmed by the service."""

    def __init__(self, base, *, settings=None):
        self.base = base
        self.confirmed = False
        self.escalation = Escalation(settings)

    def requested(self):
        return self.confirmed

    def __call__(self):
        return signal.SIGINT if self.confirmed else self.base()
