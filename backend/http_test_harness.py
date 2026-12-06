"""Reusable real-HTTP test harness for synchronous FastAPI endpoints."""

from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


_MISSING = object()


class UvicornTestServer:
    """Run an application through a real loopback Uvicorn HTTP server."""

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
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._server_exception: BaseException | None = None
        self._previous_override = _MISSING
        self._override_installed = False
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
        if self.port is None:
            raise RuntimeError("HTTP test server has not started")
        return f"http://127.0.0.1:{self.port}"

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
        config = uvicorn.Config(
            self.app,
            host="127.0.0.1",
            port=0,
            log_level="error",
            lifespan="on",
        )
        self._server = uvicorn.Server(config)

        def run_server():
            try:
                self._server.run()
            except BaseException as exc:  # pragma: no cover - surfaced by start/stop
                self._server_exception = exc

        self._thread = threading.Thread(
            target=run_server,
            name="mablytic-http-test-server",
            daemon=True,
        )
        try:
            self._thread.start()
            deadline = time.monotonic() + startup_timeout
            while time.monotonic() < deadline:
                if self._server_exception is not None:
                    raise RuntimeError("Uvicorn test server failed during startup") from self._server_exception
                if self._server.started and self._server.servers:
                    sockets = self._server.servers[0].sockets or []
                    if sockets:
                        self.port = sockets[0].getsockname()[1]
                        break
                time.sleep(0.01)
            else:
                detail = ""
                if self._server_exception is not None:
                    detail = f": {self._server_exception!r}"
                raise TimeoutError(f"Uvicorn test server did not start within {startup_timeout}s{detail}")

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

    def client(self, *, timeout: float = 5.0) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=httpx.Timeout(timeout))

    def reset_database(self) -> None:
        self.base.metadata.drop_all(bind=self.engine)
        self.base.metadata.create_all(bind=self.engine)

    def stop(self, *, shutdown_timeout: float = 10.0) -> None:
        if self._server is not None:
            self._server.should_exit = True
        shutdown_error = None
        if self._thread is not None:
            self._thread.join(timeout=shutdown_timeout)
            if self._thread.is_alive():
                shutdown_error = TimeoutError("Uvicorn test server did not shut down cleanly")
        if self._override_installed:
            current = self.app.dependency_overrides.get(self.get_db, _MISSING)
            if current is self._override:
                if self._previous_override is _MISSING:
                    self.app.dependency_overrides.pop(self.get_db, None)
                else:
                    self.app.dependency_overrides[self.get_db] = self._previous_override
            self._override_installed = False
        self.engine.dispose()
        self.shutdown_complete = True
        self.started = False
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
            raise RuntimeError("Uvicorn test server failed") from self._server_exception

    def __enter__(self) -> "UvicornTestServer":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop()

