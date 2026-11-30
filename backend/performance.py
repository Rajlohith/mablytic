"""Lightweight, privacy-safe performance instrumentation.

The instrumentation records timing and aggregate database information without
logging SQL text, bind values, request bodies, headers, cookies, or user data.
It is intentionally measurement-only: it does not alter query construction,
transactions, response bodies, or endpoint behavior.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import event

log = logging.getLogger("mablytic.performance")


def _slow_query_threshold_ms() -> float:
    try:
        return max(0.0, float(os.environ.get("MABLYTIC_SLOW_QUERY_MS", "250")))
    except (TypeError, ValueError):
        return 250.0


@dataclass
class RequestMetrics:
    request_id: str
    method: str
    path: str
    started_at: float = field(default_factory=time.perf_counter)
    application_duration_ms: float = 0.0
    status_code: int = 500
    success: bool = False
    db_query_count: int = 0
    db_query_duration_ms: float = 0.0
    db_slow_query_count: int = 0
    db_connection_checkouts: int = 0
    db_query_errors: int = 0


_current_metrics: ContextVar[RequestMetrics | None] = ContextVar(
    "mablytic_request_metrics", default=None
)
_active_lock = threading.Lock()
_active_requests = 0


def current_request_id() -> str:
    metrics = _current_metrics.get()
    return metrics.request_id if metrics else "-"


def active_request_count() -> int:
    with _active_lock:
        return _active_requests


def _emit(event_name: str, **fields: Any) -> None:
    """Write one JSON object with only explicitly selected safe fields."""
    payload = {"event": event_name, **fields}
    log.info(json.dumps(payload, separators=(",", ":"), sort_keys=True))


def _statement_type(statement: str) -> str:
    first = (statement or "").lstrip().split(None, 1)
    return first[0].upper() if first else "UNKNOWN"


def _request_id_from_scope(scope) -> str:
    """Reuse a bounded caller ID for tracing, or generate a fresh one."""
    for name, value in scope.get("headers", []):
        if name.lower() != b"x-request-id":
            continue
        try:
            candidate = value.decode("ascii")
        except UnicodeDecodeError:
            break
        if 1 <= len(candidate) <= 128 and all(
            char.isalnum() or char in "._-" for char in candidate
        ):
            return candidate
        break
    return uuid.uuid4().hex


def record_query(duration_ms: float, statement: str, *, error: bool = False) -> None:
    metrics = _current_metrics.get()
    slow = duration_ms >= _slow_query_threshold_ms()
    if metrics is not None:
        metrics.db_query_count += 1
        metrics.db_query_duration_ms += duration_ms
        metrics.db_slow_query_count += int(slow)
        metrics.db_query_errors += int(error)

    if slow or error:
        _emit(
            "db_query",
            request_id=current_request_id(),
            statement_type=_statement_type(statement),
            duration_ms=round(duration_ms, 2),
            slow=slow,
            error=error,
        )


def record_connection_checkout() -> None:
    metrics = _current_metrics.get()
    if metrics is not None:
        metrics.db_connection_checkouts += 1


def install_database_instrumentation(engine) -> None:
    """Attach SQLAlchemy events once to an engine.

    SQLAlchemy exposes a checkout event after a pooled connection has been
    obtained, but not a safe pre-checkout hook for measuring QueuePool wait.
    We therefore count checkout events and time actual SQL execution. Exact
    pool-wait timing remains a deployment/runtime measurement limitation.
    """
    if getattr(engine, "_mablytic_performance_installed", False):
        return
    engine._mablytic_performance_installed = True

    @event.listens_for(engine, "before_cursor_execute")
    def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        context._mablytic_query_started = time.perf_counter()

    @event.listens_for(engine, "after_cursor_execute")
    def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        started = getattr(context, "_mablytic_query_started", None)
        if started is not None:
            record_query((time.perf_counter() - started) * 1000, statement)

    @event.listens_for(engine, "handle_error")
    def _handle_error(exception_context):
        context = exception_context.execution_context
        started = getattr(context, "_mablytic_query_started", None)
        if started is not None:
            record_query(
                (time.perf_counter() - started) * 1000,
                exception_context.statement or "",
                error=True,
            )

    @event.listens_for(engine, "checkout")
    def _checkout(dbapi_connection, connection_record, connection_proxy):
        record_connection_checkout()


class RequestTimingMiddleware:
    """ASGI middleware that logs safe request and aggregate DB timings."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        global _active_requests
        request_id = _request_id_from_scope(scope)
        metrics = RequestMetrics(
            request_id=request_id,
            method=scope.get("method", ""),
            path=scope.get("path", ""),
        )
        token = _current_metrics.set(metrics)
        with _active_lock:
            _active_requests += 1

        async def send_with_request_id(message):
            if message.get("type") == "http.response.start":
                metrics.status_code = int(message.get("status", 500))
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        error_type = None
        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception as exc:
            error_type = type(exc).__name__
            raise
        finally:
            metrics.application_duration_ms = (
                time.perf_counter() - metrics.started_at
            ) * 1000
            metrics.success = error_type is None and 200 <= metrics.status_code < 400
            fields = {
                "request_id": request_id,
                "method": metrics.method,
                "path": metrics.path,
                "status": metrics.status_code,
                "duration_ms": round(metrics.application_duration_ms, 2),
                # This is application-dispatch time, including downstream
                # middleware and dependency cleanup; no endpoint code changes
                # are needed to obtain it.
                "handler_duration_ms": round(metrics.application_duration_ms, 2),
                "success": metrics.success,
                "db_query_count": metrics.db_query_count,
                "db_query_duration_ms": round(metrics.db_query_duration_ms, 2),
                "db_slow_query_count": metrics.db_slow_query_count,
                "db_connection_checkouts": metrics.db_connection_checkouts,
                "db_query_errors": metrics.db_query_errors,
            }
            if error_type:
                fields["error_type"] = error_type
            _emit("request_complete", **fields)
            with _active_lock:
                _active_requests -= 1
            _current_metrics.reset(token)


def emit_refresh_event(**fields: Any) -> None:
    """Emit a safe background-refresh event with no source URLs or secrets."""
    _emit("news_refresh", request_id="-", **fields)


def emit_startup_event(**fields: Any) -> None:
    """Emit safe process-start timing information."""
    _emit("startup", request_id="-", **fields)
