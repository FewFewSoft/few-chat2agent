from fastapi import APIRouter

from few_chat2agent.server.orchestration import notices
from few_chat2agent.shared.contracts.wire import Completion, Identifier, Notice


def router_for(store, load_settings, perform):
    router = APIRouter()

    @router.post("/v1/notices")
    async def start_notice(request: Notice):
        return await perform(
            store, notices.start, request, load_settings, admission=True
        )

    @router.post("/v1/notices/{identifier}/end")
    async def end_notice(identifier: Identifier, request: Completion):
        return await perform(store, notices.end, identifier, request, load_settings)

    return router
