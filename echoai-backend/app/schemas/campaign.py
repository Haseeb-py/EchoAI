from datetime import date, datetime

import re
from pydantic import BaseModel, Field, field_validator, model_validator


CAMPAIGN_STATUSES = {"draft", "active", "paused", "completed", "archived"}


class CampaignCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    product: str = ""
    audience: str = ""
    goal: str = ""
    script_id: str | None = None
    persona_id: str | None = None
    context: str = ""
    call_direction: str = "outbound"
    status: str = "draft"
    contact_numbers: list[str] = Field(default_factory=list, max_length=500)
    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def validate_dates(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("End date must be on or after the start date")
        return self

    @field_validator("contact_numbers")
    @classmethod
    def validate_contact_numbers(cls, values: list[str]) -> list[str]:
        normalized = []
        for number in values:
            value = number.strip()
            if not re.fullmatch(r"\+?[0-9 ()-]+", value):
                raise ValueError("Contact numbers may contain digits, spaces, parentheses, hyphens and an optional leading +")
            digits = re.sub(r"\D", "", value)
            if not 7 <= len(digits) <= 15:
                raise ValueError("Each contact number must contain 7 to 15 digits")
            canonical = ("+" if value.startswith("+") else "") + digits
            if canonical in normalized:
                raise ValueError("Duplicate contact numbers are not allowed")
            normalized.append(canonical)
        return normalized


class CampaignUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    product: str | None = None
    audience: str | None = None
    goal: str | None = None
    script_id: str | None = None
    persona_id: str | None = None
    context: str | None = None
    call_direction: str | None = None
    status: str | None = None


class CampaignOut(BaseModel):
    id: str
    name: str
    product: str
    audience: str
    goal: str
    script_id: str | None
    persona_id: str | None
    script_snapshot_json: str = "{}"
    persona_snapshot_json: str = "{}"
    context: str
    call_direction: str = "outbound"
    status: str
    start_date: date | None = None
    end_date: date | None = None
    activated_at: datetime | None = None
    completed_at: datetime | None = None
    archived_at: datetime | None = None

    class Config:
        from_attributes = True


class CampaignListItem(CampaignOut):
    lead_count: int
