from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base


class ServiceConnection(Base):
    __tablename__ = "service_connections"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100))
    provider: Mapped[str] = mapped_column(String(100))
    provider_version: Mapped[str] = mapped_column(String(30), default="1")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    encrypted_credential: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    revision: Mapped[int] = mapped_column(default=1)
    last_test: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[float] = mapped_column(default=now)


class WebRequestAttempt(Base):
    __tablename__ = "web_request_attempts"
    __table_args__ = (UniqueConstraint("operation_id", "number"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    operation_id: Mapped[str] = mapped_column(ForeignKey("capability_operations.id"), index=True)
    issue_run_id: Mapped[str] = mapped_column(ForeignKey("issue_runs.id"), index=True)
    step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    number: Mapped[int]
    state: Mapped[str] = mapped_column(String(24), default="reserved")
    created_at: Mapped[float] = mapped_column(default=now)
    dispatched_at: Mapped[float | None] = mapped_column(nullable=True)
    finished_at: Mapped[float | None] = mapped_column(nullable=True)
    retry_at: Mapped[float | None] = mapped_column(nullable=True)
    code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    http_status: Mapped[int | None] = mapped_column(nullable=True)
    reported_usage: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class DiagnosticCase(Base):
    __tablename__ = "diagnostic_cases"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source_conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    target_conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    target_run_id: Mapped[str | None] = mapped_column(ForeignKey("issue_runs.id"), nullable=True)
    categories: Mapped[list] = mapped_column(JSON)
    actions: Mapped[list] = mapped_column(JSON, default=list)
    step_ids: Mapped[list] = mapped_column(JSON, default=list)
    max_reads: Mapped[int] = mapped_column(default=30)
    used_reads: Mapped[int] = mapped_column(default=0)
    allow_egress: Mapped[bool] = mapped_column(default=False)
    expires_at: Mapped[float]
    revoked_at: Mapped[float | None] = mapped_column(nullable=True)
    revision: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[float] = mapped_column(default=now)


class RepairPlan(Base):
    __tablename__ = "repair_plans"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(ForeignKey("diagnostic_cases.id"), index=True)
    source_run_id: Mapped[str] = mapped_column(ForeignKey("issue_runs.id"))
    action: Mapped[str] = mapped_column(String(30))
    step_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reason: Mapped[str] = mapped_column(Text)
    target_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(30), default="proposed")
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[float] = mapped_column(default=now)


class WebSource(Base):
    __tablename__ = "web_sources"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    operation_id: Mapped[str] = mapped_column(ForeignKey("capability_operations.id"), index=True)
    issue_run_id: Mapped[str] = mapped_column(ForeignKey("issue_runs.id"), index=True)
    step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(80))
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[float] = mapped_column(default=now)
