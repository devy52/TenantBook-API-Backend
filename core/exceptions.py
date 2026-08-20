"""
TenantBook - Centralized Exception Hierarchy & Handlers
Provides standard domain exceptions (NotFoundError, ConflictError, ValidationError)
and centralized FastAPI exception handlers returning a uniform JSON envelope:
{
    "error": {
        "code": "...",
        "message": "...",
        "details": ... (optional)
    }
}
"""

import logging
from typing import Any, Dict, Mapping, Optional, Union
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


# ── Base Application Exception ───────────────────────────────────────────────

class AppException(Exception):
    """
    Base exception for all domain and operational errors in TenantBook.
    """
    def __init__(
        self,
        message: str = "An application error occurred",
        code: str = "BAD_REQUEST",
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details
        self.headers = headers


# ── Domain-Specific Exceptions ───────────────────────────────────────────────

class NotFoundError(AppException):
    """Raised when a requested entity or resource is not found."""
    def __init__(
        self,
        message: str = "Resource not found",
        code: str = "NOT_FOUND",
        details: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
    ):
        super().__init__(
            message=message,
            code=code,
            status_code=status.HTTP_404_NOT_FOUND,
            details=details,
            headers=headers,
        )


class ConflictError(AppException):
    """Raised when a unique constraint or conflicting state prevents the action."""
    def __init__(
        self,
        message: str = "Resource conflict occurred",
        code: str = "CONFLICT",
        details: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
    ):
        super().__init__(
            message=message,
            code=code,
            status_code=status.HTTP_409_CONFLICT,
            details=details,
            headers=headers,
        )


class ValidationError(AppException):
    """Raised when payload or business-rule validation fails."""
    def __init__(
        self,
        message: str = "Validation failed",
        code: str = "VALIDATION_ERROR",
        details: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
    ):
        super().__init__(
            message=message,
            code=code,
            status_code=422,
            details=details,
            headers=headers,
        )


class UnauthorizedError(AppException):
    """Raised when authentication is missing or invalid."""
    def __init__(
        self,
        message: str = "Authentication required",
        code: str = "UNAUTHORIZED",
        details: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
    ):
        super().__init__(
            message=message,
            code=code,
            status_code=status.HTTP_401_UNAUTHORIZED,
            details=details,
            headers=headers,
        )


class ForbiddenError(AppException):
    """Raised when the authenticated user lacks permission for the action."""
    def __init__(
        self,
        message: str = "Insufficient permissions",
        code: str = "FORBIDDEN",
        details: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
    ):
        super().__init__(
            message=message,
            code=code,
            status_code=status.HTTP_403_FORBIDDEN,
            details=details,
            headers=headers,
        )


class RateLimitExceededError(AppException):
    """Raised when rate limiting threshold is exceeded."""
    def __init__(
        self,
        message: str = "Rate limit exceeded",
        code: str = "RATE_LIMIT_EXCEEDED",
        details: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
    ):
        super().__init__(
            message=message,
            code=code,
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            details=details,
            headers=headers,
        )


# ── HTTP Status to Error Code Mapping ────────────────────────────────────────

STATUS_CODE_MAP = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMIT_EXCEEDED",
    500: "INTERNAL_SERVER_ERROR",
    502: "BAD_GATEWAY",
    503: "SERVICE_UNAVAILABLE",
    504: "GATEWAY_TIMEOUT",
}


# ── Centralized Exception Handlers ───────────────────────────────────────────

async def app_exception_handler(request: Request, exc: Any) -> JSONResponse:
    """
    Handles custom domain AppException and all its subclasses.
    Returns: {"error": {"code": ..., "message": ..., "details": ...}, "detail": ...}
    """
    message = getattr(exc, "message", str(exc))
    code = getattr(exc, "code", "BAD_REQUEST")
    status_code = getattr(exc, "status_code", status.HTTP_400_BAD_REQUEST)
    details = getattr(exc, "details", None)
    headers = getattr(exc, "headers", None)

    content: Dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
        },
        "detail": message,
    }
    if details is not None:
        content["error"]["details"] = details

    return JSONResponse(
        status_code=status_code,
        content=content,
        headers=headers,
    )


async def http_exception_handler(request: Request, exc: Any) -> JSONResponse:
    """
    Handles Starlette / FastAPI HTTPException and converts to uniform error envelope.
    """
    status_code = getattr(exc, "status_code", status.HTTP_500_INTERNAL_SERVER_ERROR)
    raw_detail = getattr(exc, "detail", "An HTTP error occurred")
    code = STATUS_CODE_MAP.get(status_code, "HTTP_ERROR")
    message = str(raw_detail) if raw_detail else "An HTTP error occurred"
    headers = getattr(exc, "headers", None)

    content: Dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
        },
        "detail": raw_detail,
    }

    return JSONResponse(
        status_code=status_code,
        content=content,
        headers=headers,
    )


async def validation_exception_handler(request: Request, exc: Any) -> JSONResponse:
    """
    Handles Pydantic / FastAPI request validation errors (422 Unprocessable Content).
    """
    errors = exc.errors() if hasattr(exc, "errors") else str(exc)
    content: Dict[str, Any] = {
        "error": {
            "code": "VALIDATION_ERROR",
            "message": "Request validation failed",
            "details": errors,
        },
        "detail": errors,
    }
    return JSONResponse(
        status_code=422,
        content=content,
    )


async def generic_exception_handler(request: Request, exc: Any) -> JSONResponse:
    """
    Fallback handler for any unhandled 500 exceptions.
    Logs the exception and returns a clean, uniform 500 error envelope.
    """
    logger.exception(f"Unhandled server error on {request.method} {request.url.path}: {exc}")
    content: Dict[str, Any] = {
        "error": {
            "code": "INTERNAL_SERVER_ERROR",
            "message": "An internal server error occurred.",
        },
        "detail": "Internal Server Error",
    }
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=content,
    )


# ── Registration Helper ──────────────────────────────────────────────────────

def register_exception_handlers(app: FastAPI) -> None:
    """
    Registers all centralized exception handlers onto a FastAPI application instance.
    """
    app.add_exception_handler(AppException, app_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, generic_exception_handler)
