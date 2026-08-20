import pytest
from httpx import AsyncClient, ASGITransport
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field

from core.exceptions import (
    AppException,
    NotFoundError,
    ConflictError,
    ValidationError,
    UnauthorizedError,
    ForbiddenError,
    RateLimitExceededError,
    register_exception_handlers,
)
from main import app as main_app


@pytest.fixture
def test_app():
    """Creates a dedicated FastAPI application instance with exception handlers registered."""
    app = FastAPI()
    register_exception_handlers(app)

    class SamplePayload(BaseModel):
        name: str = Field(..., min_length=2)
        count: int = Field(..., gt=0)

    @app.get("/test/not-found")
    async def route_not_found():
        raise NotFoundError("Resource with specified ID was not found")

    @app.get("/test/conflict")
    async def route_conflict():
        raise ConflictError("A record with this identifier already exists")

    @app.get("/test/validation-custom")
    async def route_validation_custom():
        raise ValidationError("Custom business validation failed", details={"field": "count", "issue": "out_of_range"})

    @app.get("/test/unauthorized")
    async def route_unauthorized():
        raise UnauthorizedError("Missing or invalid bearer token")

    @app.get("/test/forbidden")
    async def route_forbidden():
        raise ForbiddenError("User does not have necessary permissions")

    @app.get("/test/rate-limit")
    async def route_rate_limit():
        raise RateLimitExceededError("Too many requests sent in a short interval", headers={"Retry-After": "5"})

    @app.get("/test/http-exception")
    async def route_http_exception():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Standard HTTPException not found")

    @app.post("/test/pydantic-validation")
    async def route_pydantic_validation(payload: SamplePayload):
        return {"ok": True, "data": payload.model_dump()}

    @app.get("/test/unhandled-crash")
    async def route_unhandled_crash():
        raise RuntimeError("Unexpected server catastrophe!")

    return app


@pytest.mark.asyncio
async def test_not_found_error_handler(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        res = await client.get("/test/not-found")
        assert res.status_code == 404
        data = res.json()
        assert "error" in data
        assert data["error"]["code"] == "NOT_FOUND"
        assert data["error"]["message"] == "Resource with specified ID was not found"


@pytest.mark.asyncio
async def test_conflict_error_handler(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        res = await client.get("/test/conflict")
        assert res.status_code == 409
        data = res.json()
        assert "error" in data
        assert data["error"]["code"] == "CONFLICT"
        assert data["error"]["message"] == "A record with this identifier already exists"


@pytest.mark.asyncio
async def test_validation_error_custom_handler(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        res = await client.get("/test/validation-custom")
        assert res.status_code == 422
        data = res.json()
        assert "error" in data
        assert data["error"]["code"] == "VALIDATION_ERROR"
        assert data["error"]["message"] == "Custom business validation failed"
        assert data["error"]["details"] == {"field": "count", "issue": "out_of_range"}


@pytest.mark.asyncio
async def test_unauthorized_error_handler(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        res = await client.get("/test/unauthorized")
        assert res.status_code == 401
        data = res.json()
        assert "error" in data
        assert data["error"]["code"] == "UNAUTHORIZED"
        assert data["error"]["message"] == "Missing or invalid bearer token"


@pytest.mark.asyncio
async def test_forbidden_error_handler(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        res = await client.get("/test/forbidden")
        assert res.status_code == 403
        data = res.json()
        assert "error" in data
        assert data["error"]["code"] == "FORBIDDEN"
        assert data["error"]["message"] == "User does not have necessary permissions"


@pytest.mark.asyncio
async def test_rate_limit_exceeded_error_handler(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        res = await client.get("/test/rate-limit")
        assert res.status_code == 429
        assert res.headers.get("Retry-After") == "5"
        data = res.json()
        assert "error" in data
        assert data["error"]["code"] == "RATE_LIMIT_EXCEEDED"
        assert data["error"]["message"] == "Too many requests sent in a short interval"


@pytest.mark.asyncio
async def test_fastapi_http_exception_uniform_envelope(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        res = await client.get("/test/http-exception")
        assert res.status_code == 404
        data = res.json()
        assert "error" in data
        assert data["error"]["code"] == "NOT_FOUND"
        assert data["error"]["message"] == "Standard HTTPException not found"


@pytest.mark.asyncio
async def test_pydantic_request_validation_error_handler(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://test") as client:
        # Send invalid payload (name too short, count <= 0)
        res = await client.post("/test/pydantic-validation", json={"name": "a", "count": -1})
        assert res.status_code == 422
        data = res.json()
        assert "error" in data
        assert data["error"]["code"] == "VALIDATION_ERROR"
        assert data["error"]["message"] == "Request validation failed"
        assert isinstance(data["error"]["details"], list)
        assert len(data["error"]["details"]) >= 1


@pytest.mark.asyncio
async def test_unhandled_crash_generic_handler(test_app):
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/test/unhandled-crash")
        assert res.status_code == 500
        data = res.json()
        assert "error" in data
        assert data["error"]["code"] == "INTERNAL_SERVER_ERROR"
        assert "An internal server error occurred" in data["error"]["message"]
