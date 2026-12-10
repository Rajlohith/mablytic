"""Reusable HTTP test harness for synchronous FastAPI endpoints.

The production application is still exercised through its ASGI stack.  The
transport below runs that stack in-process because the test environment does
not permit loopback sockets (and therefore cannot reliably bind Uvicorn).
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import sys
import tempfile
import threading
from pathlib import Path

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


_MISSING = object()


class _InProcessHTTPTransport(httpx.BaseTransport):
    """Bridge a synchronous httpx client to an ASGI application.

    Each request gets a bounded, isolated event-loop worker.  This retains
    ordinary HTTPX request/response, cookie, header, routing, middleware and
    dependency behavior without invoking Starlette's TestClient or requiring
    a TCP socket.
    """

    def __init__(self, app, *, timeout: float, on_exception):
        self._app = app
        self._timeout = timeout
        self._on_exception = on_exception
        self._asgi = httpx.ASGITransport(app=app, raise_app_exceptions=True)

    async def _send(self, request: httpx.Request) -> httpx.Response:
        response = await self._asgi.handle_async_request(request)
        try:
            body = await response.aread()
            return httpx.Response(
                response.status_code,
                # aread() already decompressed the body.
                headers=[(k, v) for k, v in response.headers.items() if k.lower() not in ("content-encoding", "content-length")],
                content=body,
                extensions=response.extensions,
                request=request,
            )
        finally:
            await response.aclose()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        result = []
        error = []

        def run_request():
            try:
                result.append(asyncio.run(self._send(request)))
            except BaseException as exc:  # surfaced in the caller thread
                error.append(exc)

        worker = threading.Thread(target=run_request, name="mablytic-http-request", daemon=True)
        worker.start()
        worker.join(timeout=self._timeout + 1.0)
        if worker.is_alive():
            exc = TimeoutError(f"ASGI request did not complete within {self._timeout}s")
            self._on_exception(exc)
            raise exc
        if error:
            self._on_exception(error[0])
            raise error[0]
        return result[0]

    def close(self) -> None:
        return None


class UvicornTestServer:
    """Run an application through a reusable in-process HTTP server.

    The historical name is retained so existing HTTP test modules need no
    changes.  ``base_url`` remains loopback-shaped for cookie/domain behavior,
    but no socket is opened.
    """

    def __init__(
        self,
        app,
        get_db,
        base,
        *,
        database_url: str | None = None,
        cleanup_database: bool = False,
    ):
        self.app = app
        self.get_db = get_db
        self.base = base
        self._temporary_directory: tempfile.TemporaryDirectory[str] | None = None
        if database_url is None:
            self._temporary_directory = tempfile.TemporaryDirectory(prefix="mablytic-http-")
            database_url = f"sqlite:///{Path(self._temporary_directory.name) / 'test.db'}"
        if not database_url.startswith("sqlite:///"):
            raise ValueError("UvicornTestServer requires a test-owned SQLite database URL")
        self.database_url = database_url
        self._cleanup_database = cleanup_database
        self._database_file = (
            Path(database_url.removeprefix("sqlite:///"))
            if cleanup_database and database_url.startswith("sqlite:///")
            else None
        )
        self.engine = create_engine(
            database_url,
            connect_args={"check_same_thread": False},
        )
        self.Session = sessionmaker(bind=self.engine, autoflush=False)
        self._override = self._make_db_override()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lifespan_context = None
        self._lifespan_started = False
        self._transport_exception: BaseException | None = None
        self._thread: threading.Thread | None = None
        self._server_exception: BaseException | None = None
        self._previous_override = _MISSING
        self._override_installed = False
        self._sync_dispatch_patches = []
        self.port: int | None = None
        self.started = False
        self.shutdown_complete = False

    def _make_db_override(self):
        def override_get_db():
            with self.Session() as db:
                yield db

        return override_get_db

    @property
    def base_url(self) -> str:
        if not self.started:
            raise RuntimeError("HTTP test server has not started")
        return "http://127.0.0.1"

    def start(self, *, startup_timeout: float = 10.0) -> None:
        try:
            self._start_impl(startup_timeout=startup_timeout)
        except BaseException as exc:
            # _start_impl handles failures after its worker thread is created;
            # this outer guard also covers schema, config, and thread setup.
            if not self.shutdown_complete:
                try:
                    self.stop()
                except BaseException as cleanup_error:
                    exc.add_note(f"Harness cleanup also failed: {cleanup_error!r}")
            raise

    def _start_impl(self, *, startup_timeout: float) -> None:
        self.base.metadata.create_all(bind=self.engine)
        self._previous_override = self.app.dependency_overrides.get(self.get_db, _MISSING)
        self.app.dependency_overrides[self.get_db] = self._override
        self._override_installed = True
        self._install_sync_dispatch_compat()
        try:
            self._run_async_bounded(self._startup_lifespan(), startup_timeout)
            self.started = True
            with self.client() as client:
                response = client.get("/health")
                response.raise_for_status()
        except BaseException as exc:
            try:
                self.stop()
            except BaseException as cleanup_error:
                exc.add_note(f"Harness cleanup also failed: {cleanup_error!r}")
            raise

    def _install_sync_dispatch_compat(self) -> None:
        """Avoid the Python 3.15/AnyIO sync bridge deadlock in test-only code.

        The installed runtime can execute a synchronous dependency in an
        AnyIO worker but never deliver its result back to the event loop.  We
        still exercise the real ASGI request stack; only the framework's
        test-process sync adapter is replaced with direct invocation.  This
        does not alter production imports or endpoint behavior.
        """
        if sys.version_info < (3, 15):
            return
        import fastapi.concurrency
        import fastapi.dependencies.utils
        import fastapi.routing

        async def direct_run(func, *args, **kwargs):
            return func(*args, **kwargs)

        @asynccontextmanager
        async def direct_context(cm):
            value = cm.__enter__()
            try:
                yield value
            except BaseException as exc:
                if not cm.__exit__(type(exc), exc, exc.__traceback__):
                    raise
            else:
                cm.__exit__(None, None, None)

        targets = [
            (fastapi.routing, "run_in_threadpool", direct_run),
            (fastapi.dependencies.utils, "run_in_threadpool", direct_run),
            (fastapi.concurrency, "run_in_threadpool", direct_run),
            (fastapi.dependencies.utils, "contextmanager_in_threadpool", direct_context),
            (fastapi.concurrency, "contextmanager_in_threadpool", direct_context),
        ]
        for module, name, replacement in targets:
            self._sync_dispatch_patches.append((module, name, getattr(module, name)))
            setattr(module, name, replacement)

    def _run_async_bounded(self, coroutine, timeout: float):
        result = []
        error = []

        def runner():
            try:
                result.append(asyncio.run(coroutine))
            except BaseException as exc:
                error.append(exc)

        worker = threading.Thread(target=runner, name="mablytic-http-lifecycle", daemon=True)
        self._thread = worker
        worker.start()
        worker.join(timeout=timeout)
        if worker.is_alive():
            raise TimeoutError(f"HTTP test application lifecycle did not complete within {timeout}s")
        if error:
            raise error[0]
        return result[0] if result else None

    async def _startup_lifespan(self):
        self._lifespan_context = self.app.router.lifespan_context(self.app)
        await self._lifespan_context.__aenter__()
        self._lifespan_started = True

    def client(self, *, timeout: float = 5.0) -> httpx.Client:
        if not self.started:
            raise RuntimeError("HTTP test server has not started")
        transport = _InProcessHTTPTransport(
            self.app,
            timeout=timeout,
            on_exception=self._record_transport_exception,
        )
        return httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout),
            transport=transport,
        )

    def _record_transport_exception(self, exc: BaseException) -> None:
        if not isinstance(exc, (httpx.HTTPStatusError, httpx.TimeoutException)):
            self._transport_exception = exc

    def reset_database(self) -> None:
        self.base.metadata.drop_all(bind=self.engine)
        self.base.metadata.create_all(bind=self.engine)

    def stop(self, *, shutdown_timeout: float = 10.0) -> None:
        shutdown_error = None
        if self._lifespan_context is not None and self._lifespan_started:
            try:
                self._run_async_bounded(
                    self._lifespan_context.__aexit__(None, None, None),
                    shutdown_timeout,
                )
            except BaseException as exc:
                shutdown_error = exc
        if self._override_installed:
            current = self.app.dependency_overrides.get(self.get_db, _MISSING)
            if current is self._override:
                if self._previous_override is _MISSING:
                    self.app.dependency_overrides.pop(self.get_db, None)
                else:
                    self.app.dependency_overrides[self.get_db] = self._previous_override
            self._override_installed = False
        for module, name, original in reversed(self._sync_dispatch_patches):
            setattr(module, name, original)
        self._sync_dispatch_patches.clear()
        self.engine.dispose()
        self.shutdown_complete = True
        self.started = False
        self.port = None
        self._lifespan_context = None
        self._lifespan_started = False
        self._loop = None
        if self._cleanup_database and self._database_file is not None:
            self._database_file.unlink(missing_ok=True)
            try:
                self._database_file.parent.rmdir()
            except OSError:
                pass
        if self._temporary_directory is not None:
            self._temporary_directory.cleanup()
            self._temporary_directory = None

        if shutdown_error is not None:
            raise shutdown_error
        if self._server_exception is not None:
            raise RuntimeError("HTTP test server failed") from self._server_exception
        if self._transport_exception is not None:
            raise RuntimeError("HTTP test request failed") from self._transport_exception

    def __enter__(self) -> "UvicornTestServer":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop()

