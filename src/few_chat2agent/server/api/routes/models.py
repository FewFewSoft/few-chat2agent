from fastapi import APIRouter

from few_chat2agent.server.orchestration.catalog import catalog_view


def router_for(store, load_settings, perform):
    router = APIRouter()

    @router.get("/v1/models/status")
    async def models():
        return await catalog("status")

    @router.post("/v1/models/refresh")
    async def refresh_models():
        return await catalog("refresh")

    @router.post("/v1/models/banner")
    async def banner_models():
        return await catalog("banner")

    async def catalog(action):
        return await perform(action, catalog_view, load_settings, store)

    return router
