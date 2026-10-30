from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base

ACTIVE_STATUSES = (
    "waiting_dependencies",
    "queued",
    "running",
    "pause_requested",
    "paused",
    "cancel_requested",
)
TERMINAL_STATUSES = ("succeeded", "partial", "failed", "cancelled", "skipped")


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    __table_args__ = (
        CheckConstraint("used_calls >= 0 AND max_calls > 0 AND used_calls <= max_calls"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(30), default="running")
    idempotency_key: Mapped[str] = mapped_column(String(120), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON)
    max_calls: Mapped[int]
    used_calls: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[float] = mapped_column(default=now)
    finished_at: Mapped[float | None] = mapped_column(nullable=True)


class IssueRun(Base):
    __tablename__ = "issue_runs"
    __table_args__ = (
        Index(
            "uq_issue_active",
            "issue_id",
            unique=True,
            sqlite_where=text(
                "status IN ('waiting_dependencies','queued','running','pause_requested','paused','cancel_requested')"
            ),
            postgresql_where=text(
                "status IN ('waiting_dependencies','queued','running','pause_requested','paused','cancel_requested')"
            ),
        ),
        Index(
            "uq_conversation_active",
            "conversation_id",
            unique=True,
            sqlite_where=text(
                "status IN ('waiting_dependencies','queued','running','pause_requested','paused','cancel_requested')"
            ),
            postgresql_where=text(
                "status IN ('waiting_dependencies','queued','running','pause_requested','paused','cancel_requested')"
            ),
        ),
        UniqueConstraint("workflow_run_id", "issue_id"),
        CheckConstraint("used_calls >= 0"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    workflow_run_id: Mapped[str] = mapped_column(ForeignKey("workflow_runs.id"), index=True)
    issue_id: Mapped[str | None] = mapped_column(ForeignKey("issues.id"), index=True, nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversations.id", name="fk_run_conversation"), index=True, nullable=True
    )
    status: Mapped[str] = mapped_column(String(30), index=True)
    manifest: Mapped[dict] = mapped_column(JSON)
    dependencies: Mapped[list] = mapped_column(JSON, default=list)
    bound_input_ids: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    finish_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    used_calls: Mapped[int] = mapped_column(default=0)
    active_elapsed_seconds: Mapped[float] = mapped_column(default=0.0)
    last_active_at: Mapped[float | None] = mapped_column(nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(60), nullable=True)
    lease_token: Mapped[int] = mapped_column(default=0)
    lease_expires_at: Mapped[float | None] = mapped_column(nullable=True)
    created_at: Mapped[float] = mapped_column(default=now)
    finished_at: Mapped[float | None] = mapped_column(nullable=True)


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (UniqueConstraint("issue_run_id", "slot"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    issue_run_id: Mapped[str] = mapped_column(ForeignKey("issue_runs.id"), index=True)
    slot: Mapped[str] = mapped_column(String(40))
    agent_version_id: Mapped[str] = mapped_column(ForeignKey("agent_versions.id"))
    snapshot: Mapped[dict] = mapped_column(JSON)


class RunStep(Base):
    __tablename__ = "run_steps"
    __table_args__ = (UniqueConstraint("issue_run_id", "key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    issue_run_id: Mapped[str] = mapped_column(ForeignKey("issue_runs.id"), index=True)
    key: Mapped[str] = mapped_column(String(80))
    ordinal: Mapped[int]
    slot: Mapped[str] = mapped_column(String(40))
    phase: Mapped[str] = mapped_column(String(40))
    input_step_keys: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempt_count: Mapped[int] = mapped_column(default=0)
    is_final: Mapped[bool] = mapped_column(default=False)
    input_bindings: Mapped[dict] = mapped_column(JSON, default=dict)
    delivery_repairs: Mapped[int] = mapped_column(default=0)


class StepAttempt(Base):
    __tablename__ = "step_attempts"
    __table_args__ = (UniqueConstraint("step_id", "number"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id"), index=True)
    number: Mapped[int]
    status: Mapped[str] = mapped_column(String(20), default="started")
    request: Mapped[dict] = mapped_column(JSON)
    response: Mapped[str | None] = mapped_column(Text, nullable=True)
    tool_response: Mapped[dict] = mapped_column(JSON, default=dict)
    usage: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[float] = mapped_column(default=now)
    finished_at: Mapped[float | None] = mapped_column(nullable=True)


class Artifact(Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("producer_step_id", "version", name="uq_artifact_step_version"),
        Index(
            "uq_artifact_current_step",
            "producer_step_id",
            unique=True,
            sqlite_where=text("is_current = 1"),
            postgresql_where=text("is_current = true"),
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    issue_run_id: Mapped[str] = mapped_column(ForeignKey("issue_runs.id"), index=True)
    producer_step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id"))
    title: Mapped[str] = mapped_column(String(250))
    output_slot: Mapped[str] = mapped_column(String(80))
    version: Mapped[int] = mapped_column(default=1)
    is_current: Mapped[bool] = mapped_column(default=True)
    supersedes_id: Mapped[str | None] = mapped_column(ForeignKey("artifacts.id"), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(80))
    input_refs: Mapped[list] = mapped_column(JSON)
    validation: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)


class RunEvent(Base):
    __tablename__ = "run_events"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    workflow_run_id: Mapped[str] = mapped_column(ForeignKey("workflow_runs.id"), index=True)
    issue_run_id: Mapped[str | None] = mapped_column(ForeignKey("issue_runs.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"
    owner: Mapped[str] = mapped_column(String(60), primary_key=True)
    last_seen: Mapped[float] = mapped_column(default=now, index=True)
    concurrency: Mapped[int]
