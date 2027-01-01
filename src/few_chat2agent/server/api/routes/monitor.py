from fastapi import APIRouter

from few_chat2agent.server.orchestration import projection


def router_for(store, perform):
    router = APIRouter()

    @router.get("/v1/monitor")
    async def monitor():
        return await perform(store, projection.monitor)

    return router
