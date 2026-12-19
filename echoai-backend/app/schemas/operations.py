from datetime import datetime
import re

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ScriptNode(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    type: str = Field(pattern="^(opening|discovery|pitch|objection|closing)$")
    goal: str = Field(min_length=1, max_length=500)
    prompt: str = Field(min_length=1)
    next_node_ids: list[str] = []


class ObjectionCreate(BaseModel):
    node_id: str | None = None
    category: str = Field(min_length=2, max_length=80)
    trigger_terms: list[str] = []
    approved_response: str = Field(min_length=2)


class ObjectionUpdate(BaseModel):
    node_id: str | None = None
    category: str | None = Field(default=None, min_length=2, max_length=80)
    trigger_terms: list[str] | None = None
    approved_response: str | None = Field(default=None, min_length=2)


class CallCreate(BaseModel):
    campaign_id: str
    lead_id: str | None = None
    is_test: bool = False


class TurnCreate(BaseModel):
    campaign_id: str
    sequence: int = Field(ge=0)
    speaker: str = Field(pattern="^(customer|ai|supervisor|system)$")
    transcript: str = Field(min_length=1, max_length=10000)
    occurred_at: datetime | None = None
    is_final: bool = True


class TurnResponse(BaseModel):
    call_id: str
    next_sequence: int
    current_node_id: str | None
    next_node_id: str | None
    approved_objection_response: str | None
    suggested_reply: str | None
    escalation: dict | None
    retrieval_context: list[dict] = []
    knowledge_lookup_missing: bool = False
    cognitive: dict | None = None
    llm_prompt: str


class KnowledgeMetadata(BaseModel):
    campaign_id: str | None = None
    script_id: str | None = None
    title: str = Field(min_length=2, max_length=200)
    category: str = Field(default="faq", min_length=2, max_length=80)
    status: Literal["draft", "published", "needs_review"] = "draft"


class KnowledgeCreate(KnowledgeMetadata):
    content: str = Field(min_length=2, max_length=10000)


class KnowledgeUpdate(BaseModel):
    campaign_id: str | None = None
    script_id: str | None = None
    title: str | None = Field(default=None, min_length=2, max_length=200)
    category: str | None = Field(default=None, min_length=2, max_length=80)
    content: str | None = Field(default=None, min_length=2, max_length=10000)
    status: Literal["draft", "published", "needs_review"] | None = None


class CallComplete(BaseModel):
    outcome: str = Field(min_length=2, max_length=80)
    summary: str = Field(default="", max_length=10000)
    analysis: dict | None = None
    follow_up_recommendation: str = Field(default="", max_length=5000)


class CallAnalysisPrompt(BaseModel):
    call_id: str
    transcript: list[dict]
    prompt: str


class EscalationAction(BaseModel):
    note: str = Field(default="", max_length=2000)


class CallControl(BaseModel):
    action: Literal["mute", "unmute", "hold", "resume"]


class SupervisorWhisperCreate(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class CallControl(BaseModel):
    action: Literal["mute", "unmute", "hold", "resume"]


class SupervisorWhisperCreate(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class VoiceTextTurn(BaseModel):
    campaign_id: str
    sequence: int = Field(ge=0)
    transcript: str = Field(min_length=1, max_length=10000)


class LeadCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    campaign_id: str
    assigned_agent_id: str | None = None
    name: str = Field(min_length=2, max_length=200)
    contact: str = Field(min_length=1, max_length=200)
    status: str = Field(default="new", max_length=24)

    @field_validator("contact")
    @classmethod
    def phone_number(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"\+?[0-9 ()-]+", value):
            raise ValueError("Enter a phone number using digits and an optional country code")
        digits = re.sub(r"\D", "", value)
        if not 7 <= len(digits) <= 15:
            raise ValueError("Phone number must contain 7 to 15 digits")
        return ("+" if value.startswith("+") else "") + digits


class LeadUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assigned_agent_id: str | None = None
    name: str | None = Field(default=None, min_length=2, max_length=200)
    contact: str | None = Field(default=None, max_length=200)
    status: str | None = Field(default=None, max_length=24)
    summary: str | None = Field(default=None, max_length=10000)
