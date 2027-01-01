from fastapi import APIRouter, Request
from starlette.requests import ClientDisconnect

from few_chat2agent.server.api.operations import failure, read_body, transition
from few_chat2agent.shared.contracts.wire import RESULT_LIMIT, AttemptId
from few_chat2agent.shared.json_records import read_json


def cancel_all_router(dispatcher, perform):
    router = APIRouter()

    @router.post("/v1/attempts/cancel-waits")
    async def cancel_all():
        return await perform(
            dispatcher,
            lambda engine: dict(
                type="few-chat2agent.cancel-waits",
                version=1,
                count=engine.cancel_all(),
            ),
        )

    return router


def router_for(dispatcher):
    router = APIRouter()

    @router.post("/v1/attempts/{attempt_id}/cancel-wait")
    async def cancel_wait(attempt_id: AttemptId):
        return await transition(dispatcher.cancel_wait, attempt_id)

    @router.post("/v1/attempts/{attempt_id}/worker/{event}")
    async def worker(attempt_id: AttemptId, event: str, request: Request):
        try:
            raw = await read_body(request, RESULT_LIMIT)
            payload = read_json(raw)
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, TypeError, ClientDisconnect):
            return failure(422, "Invalid supervisor report")
        return await transition(dispatcher.report, attempt_id, event, payload)

    return router
