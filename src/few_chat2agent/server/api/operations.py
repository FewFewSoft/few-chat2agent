import sqlite3

from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from few_chat2agent.server.coordination.admission import admission as admission_gate
from few_chat2agent.server.orchestration import intake, notices
from few_chat2agent.server.orchestration.recovery import batch as recovery
from few_chat2agent.server.persistence import control_plane
from few_chat2agent.shared.contracts.wire import Receipt, ResultReceipt
from few_chat2agent.shared.notifications.duration import format_duration


def failure(status, message, code=2):
    return JSONResponse(
        dict(
            type="few-chat2agent.api-error", version=1, message=message, exit_code=code
        ),
        status_code=status,
    )


async def read_body(request, limit):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > limit:
            return None
        raw.extend(chunk)
    return raw.decode()


async def transition(operation, *args):
    try:
        state = await run_in_threadpool(operation, *args)
        if isinstance(state, int):
            return {"version": 1, "state": "claimed", "execution_id": state}
        if state == "late":
            return failure(409, "Quota wait already ended or claimed", 3)
        return {"version": 1, "state": state}
    except intake.Conflict as error:
        return failure(409, str(error))
    except (
        ValueError,
        TypeError,
        KeyError,
        OverflowError,
        sqlite3.IntegrityError,
    ):
        return failure(409, "Invalid execution transition or scope")
    except (OSError, sqlite3.Error):
        return failure(503, "Execution control unavailable", 76)


def admit(directory, operation, *args):
    with admission_gate(directory):
        return operation(*args)


def make_perform(dispatcher):
    async def perform(identifier, operation, *args, declaration=False, admission=False):
        try:
            if admission and dispatcher is not None:
                result = await run_in_threadpool(
                    admit, dispatcher.root, operation, identifier, *args
                )
            else:
                result = await run_in_threadpool(operation, identifier, *args)
            if declaration:
                return ResultReceipt(
                    type="few-chat2agent.result-receipt",
                    version=2,
                    batch_id=identifier,
                    execution_id=args[0],
                )
            if isinstance(result, dict):
                return result
            if result is None:
                return failure(404, "Unknown submission ID")
            state, parallel = result
            return Receipt(id=identifier, state=state, max_parallel=parallel)
        except BlockingIOError:
            return failure(503, "Admission temporarily unavailable", 75)
        except (intake.Conflict, control_plane.DeclarationConflict) as error:
            return failure(409, str(error), 3 if operation is notices.end else 2)
        except intake.Busy as error:
            return failure(409, str(error), 75)
        except intake.Uncertain as error:
            return failure(503, str(error), 76)
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                duration = format_duration(control_plane.BUSY_SECONDS)
                return failure(503, f"Database busy after {duration}", 75)
            return failure(503, "Database unavailable", 76)
        except sqlite3.Error:
            return failure(503, "Database unavailable", 76)
        except (
            ValueError,
            OSError,
            RuntimeError,
            TypeError,
            KeyError,
            OverflowError,
            AttributeError,
        ):
            if declaration:
                return failure(
                    422, "Invalid functional result. Check agent result schema."
                )
            if operation in (notices.start, notices.end):
                return failure(422, "Check task mode, process, metadata and exit code")
            if operation.__name__ == "catalog_view":
                return failure(422, "Check the local model catalog and native cache")
            if operation is recovery.resume:
                return failure(
                    422,
                    "Check batch evidence, resource identities and recovery settings",
                )
            return failure(422, "Check manifest, project paths and service settings")

    return perform
