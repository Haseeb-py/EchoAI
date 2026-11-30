from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LeadScore(Base):
    __tablename__ = "lead_scores"
    __table_args__ = (Index("ix_lead_scores_history", "lead_id", "scored_at", "id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey("leads.id"), nullable=False)
    call_id: Mapped[str] = mapped_column(ForeignKey("calls.id"), nullable=False)
    score: Mapped[int] = mapped_column(Integer)
    factors_json: Mapped[str] = mapped_column(Text)
    version: Mapped[str] = mapped_column(String(32))
    scored_at: Mapped[datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(32))
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
