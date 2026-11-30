"""Read-only regression tests for performance instrumentation."""

from __future__ import annotations

import io
import json
import logging
import os
import unittest

from sqlalchemy import create_engine, text

from performance import RequestTimingMiddleware, install_database_instrumentation


class PerformanceInstrumentationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stream = io.StringIO()
        self.handler = logging.StreamHandler(self.stream)
        self.logger = logging.getLogger("mablytic.performance")
        self.logger.addHandler(self.handler)
        self.logger.setLevel(logging.INFO)

    async def asyncTearDown(self):
        self.logger.removeHandler(self.handler)

    async def request(self, app, path: str, request_id: str | None = None):
        messages = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        scope = {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": ([ (b"x-request-id", request_id.encode()) ] if request_id else []),
            "scheme": "http",
            "server": ("test", 80),
            "client": ("test", 1),
            "root_path": "",
        }
        await app(scope, receive, send)
        start = next(m for m in messages if m["type"] == "http.response.start")
        body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")

        class Response:
            status_code = start["status"]
            headers = {k.decode(): v.decode() for k, v in start.get("headers", [])}

            def json(self):
                return json.loads(body)

        return Response()

    async def test_request_id_timing_and_body_are_preserved(self):
        async def app(scope, receive, send):
            await receive()
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"message":"unchanged"}'})

        app = RequestTimingMiddleware(app)
        response = await self.request(app, "/ok", request_id="trace-123")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"message": "unchanged"})
        request_id = response.headers.get("x-request-id")
        self.assertIsNotNone(request_id)
        self.assertEqual(request_id, "trace-123")

        event = json.loads(self.stream.getvalue().strip().splitlines()[-1])
        self.assertEqual(event["event"], "request_complete")
        self.assertEqual(event["request_id"], request_id)
        self.assertEqual(event["path"], "/ok")
        self.assertEqual(event["status"], 200)
        self.assertTrue(event["success"])
        self.assertGreaterEqual(event["duration_ms"], 0)

    async def test_failed_response_is_timed_without_logging_sensitive_data(self):
        async def app(scope, receive, send):
            await receive()
            await send({"type": "http.response.start", "status": 422, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"detail":"validation failed"}'})

        app = RequestTimingMiddleware(app)
        response = await self.request(app, "/failure")

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "validation failed"})
        event = json.loads(self.stream.getvalue().strip().splitlines()[-1])
        self.assertEqual(event["status"], 422)
        self.assertFalse(event["success"])
        self.assertNotIn("authorization", self.stream.getvalue().lower())
        self.assertNotIn("password", self.stream.getvalue().lower())
        self.assertNotIn("secret-token", self.stream.getvalue())

    async def test_database_queries_are_aggregated_and_sql_values_are_not_logged(self):
        previous = os.environ.get("MABLYTIC_SLOW_QUERY_MS")
        os.environ["MABLYTIC_SLOW_QUERY_MS"] = "0"
        try:
            engine = create_engine("sqlite:///:memory:")
            install_database_instrumentation(engine)
            async def app(scope, receive, send):
                await receive()
                with engine.connect() as connection:
                    connection.execute(text("SELECT :private_value"), {"private_value": "secret-token"})
                await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body", "body": b'{"ok":true}'})

            app = RequestTimingMiddleware(app)
            response = await self.request(app, "/db")
        finally:
            if previous is None:
                os.environ.pop("MABLYTIC_SLOW_QUERY_MS", None)
            else:
                os.environ["MABLYTIC_SLOW_QUERY_MS"] = previous

        self.assertEqual(response.status_code, 200)
        lines = [json.loads(line) for line in self.stream.getvalue().strip().splitlines()]
        query_event = next(item for item in lines if item["event"] == "db_query")
        request_event = next(item for item in lines if item["event"] == "request_complete")
        self.assertEqual(query_event["statement_type"], "SELECT")
        self.assertNotIn("secret-token", self.stream.getvalue())
        self.assertGreaterEqual(request_event["db_query_count"], 1)
        self.assertGreaterEqual(request_event["db_connection_checkouts"], 1)
        self.assertGreaterEqual(request_event["db_query_duration_ms"], 0)


if __name__ == "__main__":
    unittest.main()
