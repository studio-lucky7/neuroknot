"""Shared HTTP errors for the FastAPI service entry points."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import OperationalError


LOGGER = logging.getLogger(__name__)


def error_detail(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def error_response(status: int, code: str, message: str, *, headers=None) -> JSONResponse:
    return JSONResponse({"detail": error_detail(code, message)}, status_code=status, headers=headers)


async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    # Existing clients may use field locations and error types from FastAPI's list.
    # Do not serialize Pydantic's input, exception context or raw decoder messages.
    issues = [
        {"loc": issue["loc"], "type": issue["type"], "msg": "입력 내용을 확인해 주세요."}
        for issue in exc.errors()
    ]
    return JSONResponse({"detail": issues}, status_code=422)


async def database_unavailable(_request: Request, exc: Exception) -> JSONResponse:
    LOGGER.warning("API database unavailable: %s", type(exc).__name__)
    return error_response(
        503, "retry_request", "잠시 후 다시 시도해 주세요.", headers={"Retry-After": "1"},
    )


async def internal_error(_request: Request, exc: Exception) -> JSONResponse:
    LOGGER.error("API request failed: %s", type(exc).__name__)
    return error_response(500, "internal_error", "요청을 처리하지 못했어요.")


def install_error_handlers(app: FastAPI) -> None:
    # FastAPI retains existing HTTPException details (string/object) and headers.
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(OperationalError, database_unavailable)
    app.add_exception_handler(Exception, internal_error)
