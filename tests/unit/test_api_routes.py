"""Exercise the local API in memory with no socket, database or worker."""

import json
import threading
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from few_chat2agent.server.api import application, operations
from few_chat2agent.server.orchestration import intake
from few_chat2agent.shared.contracts.wire import RESULT_LIMIT

IDENTIFIER = "a" * 32
BASE = (
    ("GET", "/v1/submissions/{identifier}", "lookup"),
    (
        "POST",
        "/v1/batches/{batch_id}/executions/{execution_id}/result",
        "submit_result",
    ),
    ("POST", "/v1/batches/{identifier}/review", "review"),
    ("GET", "/v1/batches/{identifier}", "batch_status"),
    ("GET", "/v1/batches/{identifier}/attempts/{attempt_id}/output", "output"),
    ("GET", "/v1/monitor", "monitor"),
    ("POST", "/v1/tasks/list", "list_tasks"),
    ("POST", "/v1/tasks/{kind}/{identifier}/status", "task_status"),
    ("POST", "/v1/notices", "start_notice"),
    ("POST", "/v1/notices/{identifier}/end", "end_notice"),
    ("GET", "/v1/models/status", "models"),
    ("POST", "/v1/models/refresh", "refresh_models"),
    ("POST", "/v1/models/banner", "banner_models"),
)
CONTROL = (
    ("GET", "/v1/service/quiescence", "quiescence"),
    ("POST", "/v1/batches/{identifier}/resume", "resume"),
    ("POST", "/v1/tasks/{identifier}/abort", "abort_task"),
    ("POST", "/v1/attempts/cancel-waits", "cancel_all"),
    ("POST", "/v1/submissions/{identifier}/abort", "abort"),
    ("POST", "/v1/attempts/{attempt_id}/cancel-wait", "cancel_wait"),
    ("POST", "/v1/attempts/{attempt_id}/worker/{event}", "worker"),
)
SUBMIT = ("POST", "/v1/submissions", "submit")


def inventory(router):
    for route in router.routes:
        # FastAPI retains included routers as nested entries in the locked version.
        if hasattr(route, "original_router"):
            yield from inventory(route.original_router)
        else:
            for method in sorted(route.methods):
                yield method, route.path, route.name


class ApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = Mock()
        self.settings = Mock()
        self.dispatcher = Mock()
        self.fingerprint = self.enterContext(
            patch.object(application, "application_fingerprint", return_value="0" * 64)
        )
        self.app = application.application(self.store, self.settings, self.dispatcher)

    async def request(self, method, path, body=b"", *, disconnect=False):
        messages = []

        async def receive():
            if disconnect:
                return {"type": "http.disconnect"}
            return {"type": "http.request", "body": body}

        async def send(message):
            messages.append(message)

        await self.app(
            {
                "type": "http",
                "method": method,
                "path": path,
                "headers": [],
                "query_string": b"",
            },
            receive,
            send,
        )
        self.assertIn((b"content-type", b"application/json"), messages[0]["headers"])
        return messages[0]["status"], json.loads(messages[1]["body"])

    async def test_order_and_dispatcher_availability(self):
        self.assertEqual(tuple(inventory(self.app)), BASE + CONTROL + (SUBMIT,))
        self.app = application.application(self.store, self.settings)
        self.assertEqual(tuple(inventory(self.app)), BASE + (SUBMIT,))
        self.fingerprint.assert_called_once_with()
        for method, path, _ in CONTROL:
            path = path.format(identifier=IDENTIFIER, attempt_id="a", event="start")
            self.assertEqual(
                await self.request(method, path), (404, {"detail": "Not Found"})
            )
        for path in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual((await self.request("GET", path))[0], 404)
        self.assertEqual((await self.request("GET", "/v1/submissions"))[0], 405)

    async def test_validation_and_stream_limits(self):
        result = f"/v1/batches/{IDENTIFIER}/executions/1/result"
        for path, body, status, message in (
            (result.replace("/1/", "/0/"), b"", 422, "Invalid batch or execution ID"),
            (result.replace("/1/", "/01/"), b"", 422, "Invalid execution ID"),
            (result, b"x" * (RESULT_LIMIT + 1), 413, "Functional result too large"),
            (result, b"\xff", 422, "Expected a complete UTF-8 functional result"),
            ("/v1/attempts/-/cancel-wait", b"", 422, "Invalid attempt ID"),
            ("/v1/attempts/a/worker/start", b"[]", 422, "Invalid supervisor report"),
            (
                "/v1/submissions",
                b'{"version":true}',
                422,
                "Expected a complete v1 batch submission",
            ),
            (
                "/v1/tasks/list",
                b'{"version":true}',
                422,
                "Check request fields and full 32-character lowercase hexadecimal ID",
            ),
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    await self.request("POST", path, body),
                    (
                        status,
                        {
                            "type": "few-chat2agent.api-error",
                            "version": 1,
                            "message": message,
                            "exit_code": 2,
                        },
                    ),
                )
        self.assertEqual((await self.request("POST", result, disconnect=True))[0], 422)
        self.store.record_declaration.assert_not_called()
        self.dispatcher.report.assert_not_called()
        self.assertEqual(
            await self.request("POST", result, b"{}"),
            (
                200,
                {
                    "type": "few-chat2agent.result-receipt",
                    "version": 2,
                    "batch_id": IDENTIFIER,
                    "execution_id": 1,
                },
            ),
        )
        self.store.record_declaration.assert_called_once_with(IDENTIFIER, 1, "{}")

    async def test_transition_and_app_local_dispatcher(self):
        other = Mock()
        application.application(Mock(), Mock(), other)
        self.dispatcher.cancel_wait.side_effect = [7, "late"]
        path = "/v1/attempts/test/cancel-wait"
        self.assertEqual(
            await self.request("POST", path),
            (200, {"version": 1, "state": "claimed", "execution_id": 7}),
        )
        self.assertEqual(
            await self.request("POST", path),
            (
                409,
                {
                    "type": "few-chat2agent.api-error",
                    "version": 1,
                    "message": "Quota wait already ended or claimed",
                    "exit_code": 3,
                },
            ),
        )
        other.cancel_wait.assert_not_called()

    async def test_admission_wraps_operation_in_worker_thread(self):
        events = []

        @contextmanager
        def gate(root):
            events.append(("enter", root, threading.get_ident()))
            try:
                yield
            finally:
                events.append(("leave", root, threading.get_ident()))

        def submit(*args):
            events.append(("submit", args, threading.get_ident()))
            raise intake.Busy("busy")

        body = json.dumps(
            dict(
                type="few-chat2agent.submission",
                version=1,
                id=IDENTIFIER,
                conversation=None,
                manifest={},
            )
        ).encode()
        with (
            patch.object(operations, "admission_gate", gate),
            patch.object(intake, "submit", submit),
        ):
            status, error = await self.request("POST", "/v1/submissions", body)
            self.assertEqual((status, error["exit_code"]), (409, 75))
            worker = events[0][2]
            self.assertNotEqual(worker, threading.get_ident())
            root = self.dispatcher.root
            args = (self.store, IDENTIFIER, {}, None, self.settings, False, None)
            self.assertEqual(
                events,
                [
                    ("enter", root, worker),
                    ("submit", args, worker),
                    ("leave", root, worker),
                ],
            )
            events.clear()
            self.app = application.application(self.store, self.settings)
            self.assertEqual(
                (await self.request("POST", "/v1/submissions", body))[0], 409
            )
            self.assertEqual([event[0] for event in events], ["submit"])
