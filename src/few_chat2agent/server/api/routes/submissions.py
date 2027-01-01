from fastapi import APIRouter, Request
from starlette.requests import ClientDisconnect

from few_chat2agent.server.api.operations import failure, read_body, transition
from few_chat2agent.server.orchestration import intake
from few_chat2agent.shared.contracts.wire import (
    LIMIT,
    ROUTE,
    Abort,
    Identifier,
    Submission,
)
from few_chat2agent.shared.json_records import read_json


def lookup_router(store, perform):
    router = APIRouter()

    @router.get(ROUTE + "/{identifier}")
    async def lookup(identifier: Identifier):
        return await perform(identifier, store.lookup)

    return router


def abort_router(dispatcher):
    router = APIRouter()

    @router.post(ROUTE + "/{identifier}/abort")
    async def abort(identifier: Identifier, request: Abort):
        return await transition(dispatcher.abort, identifier, request)

    return router


def submit_router(store, load_settings, perform):
    router = APIRouter()

    @router.post(ROUTE)
    async def submit(request: Request):
        try:
            raw = await read_body(request, LIMIT)
            if raw is None:
                return failure(413, "Submission too large")
            document = read_json(raw)
            if (
                not isinstance(document, dict)
                or not {"version", "type"} <= document.keys()
            ):
                raise ValueError
            item = Submission.model_validate(document)
        except (ValueError, ClientDisconnect):
            return failure(422, "Expected a complete v1 batch submission")
        return await perform(
            item.id,
            lambda *args: intake.submit(store, *args),
            item.manifest,
            item.conversation,
            load_settings,
            item.direct,
            item.requested_session,
            admission=True,
        )

    return router
