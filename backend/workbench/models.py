"""Explicit model registration for migrations. Domain modules own their tables."""

from workbench.assurance.models import (
    NotebookRevision,
    SkillProfileRevision,
    WorkComparison,
    WorkReceipt,
    WorkRecord,
)
from workbench.attachments.models import (
    Attachment,
    AttachmentJob,
    AttachmentRepresentation,
    AttachmentUpload,
    AttachmentVersion,
)
from workbench.capabilities.models import CapabilityOperation, CapabilitySetting
from workbench.catalog.models import Agent, AgentVersion, SkillFile, SkillVersion
from workbench.channels.gate import AccountCooldown, CallPermit, ResourceWaiter
from workbench.channels.models import Channel, ChannelVersion
from workbench.conversations.models import (
    Conversation,
    ConversationExecution,
    ConversationMember,
    IndependentReview,
    Material,
    Message,
    TaskCycle,
    TaskTransition,
)
from workbench.evaluation.models import EvaluationRun
from workbench.experiments.models import Episode, ExperimentRun
from workbench.issues.models import GraphRevision, Issue, IssueDependency, IssueRevision
from workbench.memory.models import MemoryRevision, MemorySource, TaskMemory
from workbench.permissions.models import AgentCreation, AgentPolicy, AuditEntry, ToolOperation
from workbench.project_workflows.models import (
    NodeBinding,
    NodeRun,
    NodeSubmission,
    ProjectWorkflow,
    ProjectWorkflowRun,
    WorkflowCommand,
    WorkflowEvent,
    WorkflowTemplate,
    WorkflowTemplateVersion,
)
from workbench.projects.models import (
    AgentExperiment,
    ExperimentLink,
    ExperimentSubmission,
    Project,
    SceneTemplate,
)
from workbench.qq_integration.models import (
    QQBot,
    QQDestination,
    QQGrant,
    QQPairing,
    QQPublication,
    QQReceipt,
    QQTarget,
)
from workbench.resources.models import (
    DiagnosticCase,
    RepairPlan,
    ServiceConnection,
    WebRequestAttempt,
    WebSource,
)
from workbench.runtime.models import (
    AgentRun,
    Artifact,
    IssueRun,
    RunEvent,
    RunStep,
    StepAttempt,
    WorkerHeartbeat,
    WorkflowRun,
)
from workbench.runtime.stream_models import StreamDraft
from workbench.simulation.sessions import ScenarioComparison, ScenarioSession

__all__ = [
    "QQBot",
    "QQDestination",
    "QQGrant",
    "QQPairing",
    "QQPublication",
    "QQReceipt",
    "QQTarget",
    "ProjectWorkflow",
    "ProjectWorkflowRun",
    "NodeBinding",
    "NodeRun",
    "NodeSubmission",
    "WorkflowCommand",
    "WorkflowEvent",
    "WorkflowTemplate",
    "WorkflowTemplateVersion",
    "NotebookRevision",
    "SkillProfileRevision",
    "WorkComparison",
    "WorkReceipt",
    "WorkRecord",
    "Project",
    "SceneTemplate",
    "AgentExperiment",
    "ExperimentLink",
    "ExperimentSubmission",
    "Attachment",
    "AttachmentVersion",
    "AttachmentRepresentation",
    "AttachmentJob",
    "AttachmentUpload",
    "ScenarioComparison",
    "ScenarioSession",
    "ResourceWaiter",
    "DiagnosticCase",
    "RepairPlan",
    "ServiceConnection",
    "WebSource",
    "WebRequestAttempt",
    "EvaluationRun",
    "CapabilityOperation",
    "CapabilitySetting",
    "AccountCooldown",
    "CallPermit",
    "TaskMemory",
    "MemoryRevision",
    "MemorySource",
    "StreamDraft",
    "AgentPolicy",
    "AgentCreation",
    "ToolOperation",
    "AuditEntry",
    "Conversation",
    "ConversationExecution",
    "ConversationMember",
    "IndependentReview",
    "Material",
    "Message",
    "TaskCycle",
    "TaskTransition",
    "Channel",
    "ChannelVersion",
    "Agent",
    "AgentVersion",
    "SkillVersion",
    "SkillFile",
    "Issue",
    "IssueRevision",
    "IssueDependency",
    "WorkflowRun",
    "IssueRun",
    "AgentRun",
    "RunStep",
    "StepAttempt",
    "Artifact",
    "RunEvent",
    "ExperimentRun",
    "Episode",
    "WorkerHeartbeat",
    "GraphRevision",
]
