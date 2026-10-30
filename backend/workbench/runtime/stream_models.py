"""Public incremental text only. Provider reasoning remains in protocol continuation."""

from sqlalchemy import JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import now
from workbench.db import Base


class StreamDraft(Base):
    __tablename__ = "stream_drafts"
    attempt_id: Mapped[str] = mapped_column(ForeignKey("step_attempts.id"), primary_key=True)
    step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id"), index=True)
    sequence: Mapped[int] = mapped_column(default=0)
    state: Mapped[str] = mapped_column(String(30), default="connecting")
    content: Mapped[str] = mapped_column(Text, default="")
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    usage: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[float] = mapped_column(default=now)
