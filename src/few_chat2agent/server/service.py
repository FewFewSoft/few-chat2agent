"""Foreground control plane. Only the service opens the application database."""

import logging
import os
import signal

import uvicorn

from few_chat2agent.server.api.application import application
from few_chat2agent.server.orchestration import (
    boot_recovery,
    scheduler,
)
from few_chat2agent.server.persistence import control_plane, worker_identity
from few_chat2agent.server.persistence.control_plane import Store
from few_chat2agent.shared import endpoint
from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.worker.engines import handoff_config


class ForegroundServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started and not self.should_exit:
            endpoint.notify_ready()


class DatabaseStartupError(ValueError):
    """Database initialization failed before reconciliation or readiness."""


def serve(data, load_settings=handoff_config.load, *, execute=True):
    previous = os.umask(0o077)
    try:
        with endpoint.namespace(data):
            try:
                path = data / endpoint.DATABASE

                def startup(db):
                    if load_settings is handoff_config.load_null_only:
                        control_plane.verify_null_history(db)
                    boot_recovery.reconcile(
                        db, data, *worker_identity.local_identity(path)
                    )

                store = Store(path, startup=startup)
            except Exception as error:
                raise DatabaseStartupError(
                    f"Database initialization failed: {error}"
                ) from error
            dispatcher = scheduler.Scheduler(store) if execute else None
            if dispatcher:
                dispatcher.load_settings = load_settings
                dispatcher.reconcile()
                dispatcher.purge_due()
            config = uvicorn.Config(
                application(store, load_settings, dispatcher),
                access_log=False,
                proxy_headers=False,
                ws="none",
                log_level="warning",
            )
            server = ForegroundServer(config)
            # Uvicorn re-raises captured signals after shutdown. Keep the
            # namespace cleanup on the normal unwinding path.
            handler = signal.signal(signal.SIGTERM, signal.default_int_handler)
            try:
                with endpoint.listener(data) as listener:
                    if dispatcher:
                        dispatcher.thread.start()
                    try:
                        server.run(sockets=[listener])
                    except KeyboardInterrupt:
                        if not server.should_exit:
                            raise
            finally:
                if dispatcher and dispatcher.thread.ident is not None:
                    dispatcher.stop.set()
                    dispatcher.thread.join()
                signal.signal(signal.SIGTERM, handler)
    finally:
        os.umask(previous)


def main():
    logging.basicConfig(level=logging.INFO)
    try:
        data = runtime_context.coordination_path("data")
        if runtime_context.null_bound():
            handoff_config.load_null_only()
            serve(data, handoff_config.load_null_only)
        else:
            serve(data)
    except DatabaseStartupError as error:
        logging.error(
            "%s. Inspect the database and backups before retrying setup.", error
        )
        return 78
    return 0
