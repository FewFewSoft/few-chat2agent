from fastapi import APIRouter, Request
from starlette.requests import ClientDisconnect

from few_chat2agent.server.api.operations import failure, read_body
from few_chat2agent.server.orchestration import history, projection
from few_chat2agent.server.orchestration.recovery import batch as recovery
from few_chat2agent.shared.contracts.wire import (
    RESULT_LIMIT,
    RESULT_ROUTE,
    AttemptId,
    ExecutionId,
    Identifier,
    Recovery,
)


def router_for(store, perform):
    router = APIRouter()

    @router.post(RESULT_ROUTE)
    async def submit_result(
        batch_id: Identifier, execution_id: ExecutionId, request: Request
    ):
        try:
            if request.path_params["execution_id"] != str(execution_id):
                return failure(422, "Invalid execution ID")
            raw = await read_body(request, RESULT_LIMIT)
        except (ValueError, ClientDisconnect):
            return failure(422, "Expected a complete UTF-8 functional result")
        if raw is None:
            return failure(413, "Functional result too large")
        return await perform(
            batch_id, store.record_declaration, execution_id, raw, declaration=True
        )

    @router.post("/v1/batches/{identifier}/review")
    async def review(identifier: Identifier):
        return await perform(store, history.review, identifier)

    @router.get("/v1/batches/{identifier}")
    async def batch_status(identifier: Identifier):
        return await perform(store, projection.batch_status, identifier)

    @router.get("/v1/batches/{identifier}/attempts/{attempt_id}/output")
    async def output(identifier: Identifier, attempt_id: AttemptId, offset: int = 0):
        if not 0 <= offset < 2**63:
            return failure(422, "Invalid log offset")
        return await perform(store, projection.output, identifier, attempt_id, offset)

    return router


def resume_router(store, load_settings, perform):
    router = APIRouter()

    @router.post("/v1/batches/{identifier}/resume")
    async def resume(identifier: Identifier, request: Recovery):
        return await perform(
            store,
            recovery.resume,
            identifier,
            request,
            load_settings,
            admission=True,
        )

    return router
