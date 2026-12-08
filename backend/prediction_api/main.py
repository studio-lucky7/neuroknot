"""Production integration app using the existing identity API and a bounded PG pool."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
import logging
import os
import time
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg.conninfo import conninfo_to_dict
from psycopg_pool import ConnectionPool

from neuroknot_ml.production_repository import RowPredictionRepository

from ..auth_service.main import create_app as create_auth_app
from .content import RetrievalCatalog
from .plans import Plans
from .router import RETRYABLE, create_router


LOGGER = logging.getLogger("uvicorn.error")
MAX_REQUEST_BYTES = 16 * 1024


@dataclass(frozen=True)
class Config:
    database_url: str
    plan_key: bytes
    plan_ttl_seconds: int = 300
    pool_max_size: int = 8
    lock_timeout_ms: int = 2_000
    statement_timeout_ms: int = 8_000

    @classmethod
    def from_environment(cls):
        database_url = os.environ.get("PREDICTION_DATABASE_URL") or os.environ.get("DATABASE_URL")
        if not database_url:
            raise ValueError("PREDICTION_DATABASE_URL or DATABASE_URL is required")
        return cls(
            database_url.replace("postgresql+psycopg://", "postgresql://", 1),
            os.environ.get("PREDICTION_PLAN_KEY", "").encode("utf-8"),
            int(os.environ.get("PREDICTION_PLAN_TTL", "300")),
            int(os.environ.get("PREDICTION_POOL_SIZE", "8")),
            int(os.environ.get("PREDICTION_LOCK_TIMEOUT_MS", "2000")),
            int(os.environ.get("PREDICTION_STATEMENT_TIMEOUT_MS", "8000")),
        )

    def make_pool(self):
        params = conninfo_to_dict(self.database_url)
        if not 1 <= self.pool_max_size <= 64:
            raise ValueError("PREDICTION_POOL_SIZE must be 1–64")
        if not 0 < self.lock_timeout_ms < self.statement_timeout_ms <= 120_000:
            raise ValueError("Prediction timeouts must satisfy 0 < lock < statement <= 120000 ms")
        options = (
            f"{params.get('options', '')} -c lock_timeout={self.lock_timeout_ms} "
            f"-c statement_timeout={self.statement_timeout_ms}"
        ).strip()
        return ConnectionPool(self.database_url, min_size=1, max_size=self.pool_max_size, open=False,
                              timeout=3, kwargs={"connect_timeout": 3, "options": options})


class PredictionHTTPBoundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/prediction/"):
            return await self.app(scope, receive, send)
        request_id = uuid4().hex
        start = time.perf_counter()
        status = 500
        started = False

        async def send_traced(message):
            nonlocal status, started
            if message["type"] == "http.response.start":
                started = True
                status = message["status"]
                state = scope.get("state", {})
                elapsed = (time.perf_counter() - start) * 1_000
                auth_ms = state.get("prediction_auth_ms", 0.0)
                store_ms = state.get("prediction_store_ms", 0.0)
                timing = f"server;dur={elapsed:.3f}, auth;dur={auth_ms:.3f}, store;dur={store_ms:.3f}"
                message["headers"] = [
                    *message.get("headers", ()), (b"x-request-id", request_id.encode("ascii")),
                    (b"cache-control", b"no-store"), (b"server-timing", timing.encode("ascii")),
                ]
            await send(message)

        async def bounded_body():
            body = bytearray()
            while True:
                message = await receive()
                if message["type"] != "http.request":
                    return None
                chunk = message.get("body", b"")
                if len(body) + len(chunk) > MAX_REQUEST_BYTES:
                    response = JSONResponse(
                        {"detail": {"code": "request_too_large", "message": "학습 요청이 너무 커요."}},
                        status_code=413,
                    )
                    await response(scope, receive, send_traced)
                    return None
                body.extend(chunk)
                if not message.get("more_body"):
                    return bytes(body)

        try:
            if scope["method"] not in {"POST", "PATCH"}:
                return await self.app(scope, receive, send_traced)
            body = await bounded_body()
            if body is None:
                return
            delivered = False

            async def receive_buffered():
                nonlocal delivered
                if delivered:
                    return await receive()
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}

            return await self.app(scope, receive_buffered, send_traced)
        except Exception as error:
            LOGGER.error("prediction request_id=%s error_class=%s", request_id, type(error).__name__)
            if started:
                raise
            response = JSONResponse(
                {"detail": {"code": "internal_error", "message": "학습 요청을 처리하지 못했어요."}},
                status_code=500,
            )
            return await response(scope, receive, send_traced)
        finally:
            state = scope.get("state", {})
            route = getattr(scope.get("route"), "path", "unmatched")
            elapsed = (time.perf_counter() - start) * 1_000
            auth_ms = state.get("prediction_auth_ms", 0.0)
            store_ms = state.get("prediction_store_ms", 0.0)
            LOGGER.info(
                "prediction request_id=%s route=%s status=%s http_ms=%.2f auth_call_ms=%.2f store_call_ms=%.2f "
                "other_ms=%.2f candidates=%s exhausted=%s retry_answer=%s retryable=%s retry_stage=%s "
                "model=elo policy=coverage-first-v1/combined-v1",
                request_id, route, status, elapsed, auth_ms, store_ms, max(0.0, elapsed - auth_ms - store_ms),
                state.get("prediction_candidate_count"),
                state.get("prediction_exhausted"), state.get("prediction_retry_answer"),
                state.get("prediction_retryable"), state.get("prediction_retry_stage"),
            )


def create_app(config: Config | None = None, *, send_reset=None) -> FastAPI:
    config = config if config is not None else Config.from_environment()
    plans = Plans(config.plan_key, config.plan_ttl_seconds)
    pool = config.make_pool()

    @asynccontextmanager
    async def lifespan(_app):
        pool.open()
        try:
            yield
        finally:
            pool.close()

    app = create_auth_app(config.database_url, send_reset, lifespan=lifespan, connection_factory=pool.connection)
    app.title = "NeuroKnot 학습 API"
    app.state.prediction_pool = pool
    app.include_router(create_router(RowPredictionRepository(pool.connection), RetrievalCatalog(pool.connection), plans))
    app.add_middleware(PredictionHTTPBoundary)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if not request.url.path.startswith("/prediction/"):
            return await request_validation_exception_handler(request, exc)
        return JSONResponse(
            {"detail": {"code": "invalid_request", "message": "학습 요청을 확인해 주세요."}},
            status_code=422,
        )

    @app.get("/health", tags=["Health"])
    def health():
        return {"status": "ok"}

    @app.get("/health/db", tags=["Health"])
    def readiness():
        try:
            with pool.connection() as connection:
                ready, = connection.execute("""
                    SELECT to_regclass('passages') IS NOT NULL
                       AND to_regclass('pred_cursor') IS NOT NULL
                       AND EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('users')
                                   AND attname = 'prediction_subject' AND NOT attisdropped)
                       AND EXISTS (SELECT 1 FROM pg_extension WHERE extname='vector')
                """).fetchone()
        except RETRYABLE as error:
            LOGGER.warning("Prediction database readiness failure: %s", type(error).__name__)
            ready = False
        if not ready:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ok"}

    return app
