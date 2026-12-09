"""Strict Pydantic schemas for AI audit requests, responses, and history."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


RiskLevel = Literal["GREEN", "AMBER", "RED"]
OutputLanguage = Literal["English", "Hindi"]


class ClauseFinding(BaseModel):
    """A single risky clause or dark pattern with its plain-language consumer impact."""

    clause: str = Field(..., min_length=1, description="Exact fee, clause, or pattern found")
    impact: str = Field(..., min_length=1, description="Plain-language impact on the consumer")


class AuditResult(BaseModel):
    """Strict JSON schema enforced on the LLM audit output."""

    risk_level: RiskLevel = Field(..., description="Overall consumer risk rating: GREEN, AMBER, or RED")
    risk_score: int = Field(..., ge=1, le=100, description="Numeric risk score from 1 (safe) to 100 (predatory)")
    headline: str = Field(..., min_length=1, description="One-sentence plain-language verdict")
    hidden_costs: list[ClauseFinding] = Field(default_factory=list)
    exit_and_renewal_traps: list[ClauseFinding] = Field(default_factory=list)
    privacy_or_rights_red_flags: list[ClauseFinding] = Field(default_factory=list)
    questions_to_ask: list[str] = Field(default_factory=list)

    @field_validator("risk_level", mode="before")
    @classmethod
    def normalize_risk_level(cls, value: str) -> str:
        if isinstance(value, str):
            upper = value.strip().upper()
            if upper in ("GREEN", "AMBER", "RED"):
                return upper
        raise ValueError("risk_level must be one of GREEN, AMBER, or RED")


class TextAuditRequest(BaseModel):
    """Payload for auditing webpage DOM text or pasted T&C/checkout text."""

    text: str = Field(..., min_length=20, max_length=120_000, description="Extracted webpage or contract text")
    language: OutputLanguage = Field(default="English", description="Output language for findings")
    source_type: Literal["text", "webpage"] = Field(default="text")
    source_label: Optional[str] = Field(default=None, max_length=255)
    prechecked_items: list[str] = Field(
        default_factory=list,
        description="Pre-checked checkboxes or radio inputs detected on the page",
    )


class AuditResponse(AuditResult):
    """API response extending AuditResult with persisted metadata."""

    audit_id: int
    source_type: str
    source_label: Optional[str] = None
    language: str
    cached: bool = False
    created_at: datetime


class AuditHistoryItem(BaseModel):
    """Summary entry returned by GET /api/v1/history."""

    id: int
    source_type: str
    source_label: Optional[str] = None
    language: str
    risk_score: int
    risk_level: RiskLevel
    headline: str
    summary: AuditResult
    created_at: datetime
