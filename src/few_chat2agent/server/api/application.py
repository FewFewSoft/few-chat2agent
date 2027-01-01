from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from few_chat2agent.server.api.operations import failure, make_perform
from few_chat2agent.server.api.routes import (
    attempts,
    batches,
    models,
    monitor,
    notices,
    service,
    submissions,
    tasks,
)
from few_chat2agent.shared.bundle import application_fingerprint


def application(store, load_settings, dispatcher=None):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        if "execution_id" in request.path_params:
            return failure(422, "Invalid batch or execution ID")
        if "attempt_id" in request.path_params:
            return failure(422, "Invalid attempt ID")
        return failure(
            422, "Check request fields and full 32-character lowercase hexadecimal ID"
        )

    # Keep the original matching order, including the interleaved dispatcher routes.
    perform = make_perform(dispatcher)
    app.include_router(submissions.lookup_router(store, perform))
    app.include_router(batches.router_for(store, perform))
    app.include_router(monitor.router_for(store, perform))
    app.include_router(tasks.router_for(store, perform))
    app.include_router(notices.router_for(store, load_settings, perform))
    app.include_router(models.router_for(store, load_settings, perform))

    if dispatcher is not None:
        fingerprint = application_fingerprint()
        app.include_router(
            service.router_for(store, load_settings, dispatcher, fingerprint)
        )
        app.include_router(batches.resume_router(store, load_settings, perform))
        app.include_router(tasks.abort_router(dispatcher))
        app.include_router(attempts.cancel_all_router(dispatcher, perform))
        app.include_router(submissions.abort_router(dispatcher))
        app.include_router(attempts.router_for(dispatcher))

    app.include_router(submissions.submit_router(store, load_settings, perform))
    return app
