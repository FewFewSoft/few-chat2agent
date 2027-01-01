from fastapi import APIRouter

from few_chat2agent.server.persistence import control_plane
from few_chat2agent.worker.engines import handoff_config


def router_for(store, load_settings, dispatcher, fingerprint):
    router = APIRouter()

    @router.get("/v1/service/quiescence")
    def quiescence(setup: bool = False):
        status = {"type": "few-chat2agent.quiescence", "version": 1}

        with store.snapshot() as db:
            if load_settings is handoff_config.load_null_only:
                control_plane.verify_null_history(db)
            idle = control_plane.quiescent(db) and not dispatcher.children
            if setup:
                status.update(
                    revision=control_plane.verify_current(db),
                    fingerprint=fingerprint,
                )
        return dict(status, idle=idle)

    return router
