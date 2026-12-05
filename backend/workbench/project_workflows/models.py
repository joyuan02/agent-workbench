from sqlalchemy import JSON, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from workbench.common import new_id, now
from workbench.db import Base


class WorkflowTemplate(Base):
    __tablename__ = "workflow_templates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(200))
    draft_revision: Mapped[int] = mapped_column(default=1)
    draft_definition: Mapped[dict] = mapped_column(JSON)
    builtin_key: Mapped[str | None] = mapped_column(String(60), unique=True)


class WorkflowTemplateVersion(Base):
    __tablename__ = "workflow_template_versions"
    __table_args__ = (UniqueConstraint("template_id", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    template_id: Mapped[str] = mapped_column(ForeignKey("workflow_templates.id"))
    version: Mapped[int]
    definition: Mapped[dict] = mapped_column(JSON)
    definition_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[float] = mapped_column(default=now)


class ProjectWorkflow(Base):
    __tablename__ = "project_workflows"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    parent_conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id"))
    template_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("workflow_template_versions.id")
    )
    title: Mapped[str] = mapped_column(String(200))
    draft_revision: Mapped[int] = mapped_column(default=1)
    definition: Mapped[dict] = mapped_column(JSON)
    mapping: Mapped[dict] = mapped_column(JSON)
    role_bindings: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)


class ProjectWorkflowRun(Base):
    __tablename__ = "project_workflow_runs"
    __table_args__ = (
        Index(
            "uq_project_workflow_active",
            "project_workflow_id",
            unique=True,
            sqlite_where=text("finished_at IS NULL"),
            postgresql_where=text("finished_at IS NULL"),
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_workflow_id: Mapped[str] = mapped_column(ForeignKey("project_workflows.id"), index=True)
    predecessor_run_id: Mapped[str | None] = mapped_column(ForeignKey("project_workflow_runs.id"))
    status: Mapped[str] = mapped_column(String(30), default="running")
    stop_intent: Mapped[str | None] = mapped_column(String(30))
    snapshot: Mapped[dict] = mapped_column(JSON)
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    last_polled_at: Mapped[float] = mapped_column(default=0)
    revision: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[float] = mapped_column(default=now)
    finished_at: Mapped[float | None]


class NodeRun(Base):
    __tablename__ = "project_workflow_node_runs"
    __table_args__ = (
        UniqueConstraint("run_id", "node_key"),
        Index(
            "uq_project_workflow_task_reservation",
            "conversation_id",
            unique=True,
            sqlite_where=text("reservation_released_at IS NULL"),
            postgresql_where=text("reservation_released_at IS NULL"),
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("project_workflow_runs.id"), index=True)
    node_key: Mapped[str] = mapped_column(String(60))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"))
    planned_execution_id: Mapped[str | None] = mapped_column(String(36), unique=True)
    execution_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversation_executions.id"), unique=True
    )
    output_artifact_id: Mapped[str | None] = mapped_column(ForeignKey("artifacts.id"))
    reused_from_node_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("project_workflow_node_runs.id", name="fk_workflow_node_reuse_origin")
    )
    status: Mapped[str] = mapped_column(String(30), default="pending")
    reason: Mapped[dict | None] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(default=1)
    updated_at: Mapped[float] = mapped_column(default=now)
    reservation_released_at: Mapped[float | None]


class NodeSubmission(Base):
    __tablename__ = "project_workflow_submissions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    node_run_id: Mapped[str] = mapped_column(
        ForeignKey("project_workflow_node_runs.id"), unique=True
    )
    kind: Mapped[str] = mapped_column(String(30))
    artifact_id: Mapped[str | None] = mapped_column(ForeignKey("artifacts.id"))
    content_hash: Mapped[str] = mapped_column(String(64))
    data: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)


class NodeBinding(Base):
    __tablename__ = "project_workflow_bindings"
    __table_args__ = (UniqueConstraint("node_run_id", "input_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    node_run_id: Mapped[str] = mapped_column(
        ForeignKey("project_workflow_node_runs.id"), index=True
    )
    input_key: Mapped[str] = mapped_column(String(60))
    upstream_node_id: Mapped[str | None] = mapped_column(
        ForeignKey("project_workflow_node_runs.id")
    )
    artifact_id: Mapped[str | None] = mapped_column(ForeignKey("artifacts.id"), index=True)
    submission_id: Mapped[str | None] = mapped_column(ForeignKey("project_workflow_submissions.id"))
    source: Mapped[dict] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64))


class WorkflowCommand(Base):
    __tablename__ = "project_workflow_commands"
    __table_args__ = (UniqueConstraint("scope_id", "request_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    scope_id: Mapped[str] = mapped_column(String(120))
    request_key: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict] = mapped_column(JSON)


class WorkflowEvent(Base):
    __tablename__ = "project_workflow_events"
    __table_args__ = (Index("ix_project_workflow_events_run_cursor", "run_id", "id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("project_workflow_runs.id"))
    node_key: Mapped[str | None] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(30))
    data: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[float] = mapped_column(default=now)
