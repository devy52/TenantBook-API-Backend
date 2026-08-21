import uuid
from typing import Any, Dict, Optional
from pydantic import BaseModel, Field


class WebhookPayload(BaseModel):
    event_id: str = Field(..., description="Unique event identifier for idempotency", min_length=1)
    event_type: str = Field(..., description="Type of event (e.g., appointment.payment_succeeded, appointment.cancelled)")
    tenant_id: uuid.UUID = Field(..., description="Tenant UUID")
    data: Dict[str, Any] = Field(default_factory=dict, description="Event specific payload data")


class WebhookResponse(BaseModel):
    status: str = Field(..., description="Status of the webhook: 'processed', 'duplicate', or 'ignored'")
    event_id: str
    message: str
