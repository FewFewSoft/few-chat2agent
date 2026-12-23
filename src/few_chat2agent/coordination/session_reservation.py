"""Exclusive session lease held through retry and quiescence."""

from few_chat2agent.integrations.codex.codex_sessions import session_id


class SessionReservation:
    """One user-wide lease, independent of the project's write scopes."""

    def __init__(self):
        from contextlib import ExitStack

        self.stack = ExitStack()
        self.identity = None

    def reserve(self, value):
        from few_chat2agent.coordination import project_lock

        identity = session_id(value.lower()) if isinstance(value, str) else None
        if not identity or self.identity not in (None, identity):
            raise ValueError("Invalid or conflicting session identity")
        if self.identity:
            return
        name = "session-" + identity
        with project_lock.lock_directory() as directory:
            self.stack.enter_context(project_lock.exclusive(directory, name + ".lock"))
            fence = name + ".fence"
            project_lock.check_fence(directory, fence)
            project_lock.publish(directory, fence, project_lock.boot_id())
            self.fence = fence
            self.identity = identity

    def close(self, quiescent):
        from few_chat2agent.coordination import project_lock

        try:
            if self.identity and quiescent:
                project_lock.clear_fence(self.fence)
        finally:
            self.stack.close()
