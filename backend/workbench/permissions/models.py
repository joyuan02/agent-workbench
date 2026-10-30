from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base


class AgentPolicy(Base):
    __tablename__ = "agent_policies"
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), primary_key=True)
    revision: Mapped[int] = mapped_column(default=1)
    config: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[float] = mapped_column(default=now)


class AgentCreation(Base):
    __tablename__ = "agent_creations"
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), primary_key=True)
    creator_agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    issue_run_id: Mapped[str] = mapped_column(ForeignKey("issue_runs.id"), index=True)


class ToolOperation(Base):
    __tablename__ = "tool_operations"
    __table_args__ = (UniqueConstraint("attempt_id", "call_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("step_attempts.id"), index=True)
    issue_run_id: Mapped[str] = mapped_column(ForeignKey("issue_runs.id"), index=True)
    step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversations.id"), nullable=True
    )
    call_id: Mapped[str] = mapped_column(String(150))
    tool_name: Mapped[str] = mapped_column(String(100))
    arguments: Mapped[dict] = mapped_column(JSON)
    plan: Mapped[dict] = mapped_column(JSON, default=dict)
    digest: Mapped[str] = mapped_column(String(64))
    policy_snapshot: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(30), index=True)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    unit_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[float] = mapped_column(default=now)
    expires_at: Mapped[float] = mapped_column()
    decided_at: Mapped[float | None] = mapped_column(nullable=True)


class AuditEntry(Base):
    __tablename__ = "audit_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    action: Mapped[str] = mapped_column(String(100))
    summary: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[float] = mapped_column(default=now, index=True)
