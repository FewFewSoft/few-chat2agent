from fastapi import APIRouter

from few_chat2agent.server.api.operations import failure, transition
from few_chat2agent.server.orchestration import projection
from few_chat2agent.shared.contracts.wire import Abort, Identifier


def router_for(store, perform):
    router = APIRouter()

    @router.post("/v1/tasks/list")
    async def list_tasks(request: Abort):
        if len(request.projects) != 1:
            return failure(422, "Expected one project")
        return await perform(
            store, projection.scoped, request.conversation, request.projects[0]
        )

    @router.post("/v1/tasks/{kind}/{identifier}/status")
    async def task_status(kind: str, identifier: Identifier, request: Abort):
        if (
            kind not in ("task", "batch")
            or not request.projects
            or kind == "task"
            and len(request.projects) != 1
        ):
            return failure(422, "Invalid task scope")
        return await perform(
            store,
            projection.scoped,
            request.conversation,
            request.projects[0],
            identifier,
            kind == "task",
            request.projects[1:],
        )

    return router


def abort_router(dispatcher):
    router = APIRouter()

    @router.post("/v1/tasks/{identifier}/abort")
    async def abort_task(identifier: Identifier, request: Abort):
        return await transition(dispatcher.abort, identifier, request, True)

    return router
