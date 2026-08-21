from datetime import datetime, timezone
from typing import Any, Dict, Optional
from pydantic import BaseModel, Field, ConfigDict


class HealthResponse(BaseModel):
    status: str = Field(default="ok", description="Service liveness status", examples=["ok"])
    db: bool = Field(default=True, description="Database connectivity indicator", examples=[True])
    version: str = Field(default="1.0.0", description="Application semantic version", examples=["1.0.0"])
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC server timestamp",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "ok",
                "db": True,
                "version": "1.0.0",
                "timestamp": "2026-08-21T18:00:00Z",
            }
        }
    )


class ErrorDetail(BaseModel):
    code: str = Field(
        ...,
        description="Machine-readable standardized error code",
        examples=["NOT_FOUND", "CONFLICT", "VALIDATION_ERROR", "UNAUTHORIZED", "FORBIDDEN", "RATE_LIMIT_EXCEEDED"],
    )
    message: str = Field(
        ...,
        description="Human-readable error description",
        examples=["Resource not found", "Staff member is already booked during this time window."],
    )
    details: Optional[Any] = Field(
        default=None,
        description="Optional granular error metadata or validation field errors",
        examples=[{"field": "start_time", "issue": "Appointment start_time must be earlier than end_time."}],
    )


class ErrorResponse(BaseModel):
    error: ErrorDetail = Field(..., description="Standardized error envelope")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "error": {
                    "code": "CONFLICT",
                    "message": "Staff member is already booked during this time window.",
                    "details": {
                        "user_id": 1,
                        "start_time": "2026-08-25T10:00:00Z",
                        "end_time": "2026-08-25T11:00:00Z",
                    },
                }
            }
        }
    )
