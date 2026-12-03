from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

HTTP_NOT_FOUND = 404


class ApiError(Exception):
    """Structured API error mapped to the uniform error envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        detail: str | None = None,
    ) -> None:
        """Initialize API error with HTTP status, i18n code, and detail."""
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.detail = detail


def _error_response(
    status_code: int,
    code: str,
    detail: str | None = None,
) -> JSONResponse:
    """Build a JSON response following the uniform error envelope."""
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "detail": detail},
    )


def _handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
    """Convert ApiError exceptions into JSON error envelopes."""
    return _error_response(exc.status_code, exc.code, exc.detail)


def _handle_validation(
    _request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Convert Pydantic validation errors into JSON error envelopes."""
    return _error_response(422, "validation_error", str(exc.errors()))


def _handle_http(
    _request: Request,
    exc: StarletteHTTPException,
) -> JSONResponse:
    """Convert HTTP errors into JSON error envelopes."""
    code = "not_found" if exc.status_code == HTTP_NOT_FOUND else "http_error"
    detail = str(exc.detail) if exc.detail else None
    return _error_response(exc.status_code, code, detail)


def _handle_unexpected(_request: Request, exc: Exception) -> JSONResponse:
    """Convert unhandled exceptions into a 500 JSON error envelope."""
    return _error_response(500, "internal_error", str(exc))


def register_error_handlers(app: FastAPI) -> None:
    """Register uniform JSON error handlers on a FastAPI application."""
    app.add_exception_handler(ApiError, _handle_api_error)  # type: ignore[arg-type]
    app.add_exception_handler(
        RequestValidationError,
        _handle_validation,  # type: ignore[arg-type]
    )
    app.add_exception_handler(
        StarletteHTTPException,
        _handle_http,  # type: ignore[arg-type]
    )
    app.add_exception_handler(Exception, _handle_unexpected)
