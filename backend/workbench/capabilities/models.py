from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base


class CapabilitySetting(Base):
    __tablename__ = "capability_settings"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    revision: Mapped[int] = mapped_column(default=1)
    provider_version: Mapped[str | None] = mapped_column(String(30), nullable=True)
    updated_at: Mapped[float] = mapped_column(default=now)


class CapabilityOperation(Base):
    __tablename__ = "capability_operations"
    __table_args__ = (UniqueConstraint("attempt_id", "call_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    issue_run_id: Mapped[str] = mapped_column(ForeignKey("issue_runs.id"), index=True)
    step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id"), index=True)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("step_attempts.id"), index=True)
    call_id: Mapped[str] = mapped_column(String(160))
    capability_id: Mapped[str] = mapped_column(String(100))
    parent_operation_id: Mapped[str | None] = mapped_column(
        ForeignKey("capability_operations.id"), nullable=True
    )
    snapshot: Mapped[dict] = mapped_column(JSON)
    arguments: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(30), default="queued")
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    storage_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[float] = mapped_column(default=now)
    finished_at: Mapped[float | None] = mapped_column(nullable=True)
