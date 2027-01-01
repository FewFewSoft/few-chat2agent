"""Unix-only HTTP transport."""

import http.client
import json
import os
import socket
import struct

from pydantic import TypeAdapter

from few_chat2agent.shared import endpoint, runtime_storage
from few_chat2agent.shared import runtime as runtime_context
from few_chat2agent.shared.contracts.task_result import FunctionalResult
from few_chat2agent.shared.contracts.wire import (
    CATALOG_LIMIT,
    LIMIT,
    RESULT_ROUTE,
    ROUTE,
    Abort,
    AttemptId,
    BannerCatalog,
    Control,
    Document,
    ExecutionId,
    Failure,
    Identifier,
    Quiescence,
    Receipt,
    ResultReceipt,
    ReviewReceipt,
    SetupStatus,
    Submission,
)


class ClientError(RuntimeError):
    def __init__(self, message, code=2):
        super().__init__(message)
        self.code = code


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, *, timeout=20):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = endpoint.connect(self.path, timeout=self.timeout)


class Client:
    def __init__(self, data=None):
        self.data = (
            data if data is not None else runtime_context.coordination_path("data")
        )

    def submit(self, request: Submission):
        return self.request(request.id, request.model_dump_json().encode())

    def lookup(self, identifier):
        return self.request(identifier, None)

    def request(self, identifier, body):
        TypeAdapter(Identifier).validate_python(identifier, strict=True)
        path = ROUTE if body is not None else f"{ROUTE}/{identifier}"
        receipt = self._send(
            path, body, Receipt, f"Look up submission {identifier} before retrying."
        )
        if receipt.id != identifier:
            raise ClientError("Mismatched submission receipt")
        return receipt

    def submit_result(self, batch_id: str, execution_id: int, result: FunctionalResult):
        TypeAdapter(Identifier).validate_python(batch_id, strict=True)
        TypeAdapter(ExecutionId).validate_python(execution_id, strict=True)
        receipt = self._send(
            RESULT_ROUTE.format(batch_id=batch_id, execution_id=execution_id),
            result.model_dump_json().encode(),
            ResultReceipt,
            "Explicitly retry the same result for the same execution.",
        )
        if (receipt.batch_id, receipt.execution_id) != (batch_id, execution_id):
            raise ClientError("Mismatched execution receipt")
        return receipt

    def read(self, path):
        return self._send(path, None, Document, "Check the requested state.")

    def action(self, path, request):
        return self._send(
            path,
            request.model_dump_json().encode(),
            Document,
            "Check the current state before retrying.",
        )

    def banner_catalog(self, backend):
        path = self.data / endpoint.SOCKET
        if not runtime_storage.present(path):
            if runtime_storage.present(self.data / endpoint.WITNESS):
                raise ValueError("Orphaned socket identity")
            return None
        try:
            view = self._send(
                "/v1/models/banner",
                b"",
                BannerCatalog,
                "Check the local catalog.",
            )
        except ClientError as error:
            if isinstance(error.__cause__, ConnectionRefusedError):
                return None
            raise
        if view.backend != backend:
            raise ValueError("Catalog backend mismatch")
        return view

    def review(self, identifier):
        TypeAdapter(Identifier).validate_python(identifier, strict=True)
        receipt = self._send(
            f"/v1/batches/{identifier}/review",
            b"",
            ReviewReceipt,
            "Check batch status before retrying review.",
        )
        if receipt.batch_id != identifier:
            raise ClientError("Mismatched batch review")
        return receipt

    def batch(self, identifier):
        TypeAdapter(Identifier).validate_python(identifier, strict=True)
        return self.read(f"/v1/batches/{identifier}")

    def control(self, path, payload):
        return self._send(
            path,
            json.dumps(payload).encode(),
            Control,
            "Check current execution state.",
        )

    def abort(self, batch, conversation, projects):
        TypeAdapter(Identifier).validate_python(batch, strict=True)
        return self.control(
            f"{ROUTE}/{batch}/abort",
            Abort(conversation=conversation, projects=projects).model_dump(),
        )

    def cancel_wait(self, attempt):
        TypeAdapter(AttemptId).validate_python(attempt, strict=True)
        return self.control(f"/v1/attempts/{attempt}/cancel-wait", {})

    def setup_status(self, pid):
        return self._send(
            "/v1/service/quiescence?setup=true",
            None,
            TypeAdapter(SetupStatus | Quiescence),
            "Cannot verify backend upgrade status.",
            peer_pid=pid,
        )

    def quiescent(self, pid):
        return self._send(
            "/v1/service/quiescence",
            None,
            Quiescence,
            "Cannot verify backend quiescence.",
            peer_pid=pid,
        ).idle

    def _send(self, path, body, response_type, guidance, *, peer_pid=None):
        banner = response_type is BannerCatalog
        connection = UnixConnection(
            self.data / endpoint.SOCKET, timeout=0.5 if banner else 20
        )
        try:
            if peer_pid is not None or banner:
                connection.connect()
                assert connection.sock is not None
                credentials = connection.sock.getsockopt(
                    socket.SOL_SOCKET, socket.SO_PEERCRED, 12
                )
                pid, uid, _ = struct.unpack("3i", credentials)
                if uid != os.getuid() or (peer_pid is not None and pid != peer_pid):
                    raise ValueError("Unexpected backend socket owner")
            connection.request(
                "POST" if body is not None else "GET",
                path,
                body,
                {"Content-Type": "application/json", "Connection": "close"},
            )
            response = connection.getresponse()
            limit = LIMIT if response_type is Document else 8192
            if banner:
                limit = CATALOG_LIMIT
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("Oversized response")
            if response.status != 200:
                error = Failure.model_validate_json(raw)
                raise ClientError(error.message, error.exit_code)
            if isinstance(response_type, TypeAdapter):
                return response_type.validate_json(raw)
            return response_type.model_validate_json(raw)
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            KeyError,
            TypeError,
        ) as error:
            raise ClientError(
                f"Service unavailable or response invalid. Check few-chat2agent serve. {guidance}"
            ) from error
        finally:
            connection.close()
