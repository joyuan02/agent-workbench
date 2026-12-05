"""Revalidate immutable reuse lineage without sending or replaying old operations."""

from sqlalchemy import select

from workbench.attachments.models import AttachmentRepresentation
from workbench.attachments.service import READABLE, get_version, read_frozen
from workbench.attachments.store import MAX_IMAGE_BYTES, MAX_UPLOAD_BYTES, BlobStore
from workbench.catalog.models import Agent, AgentVersion
from workbench.catalog.service import check_skills
from workbench.channels.models import Channel
from workbench.common import fingerprint
from workbench.conversations.models import ConversationExecution, Material, Message
from workbench.conversations.task_plan import execution_run
from workbench.errors import DomainError
from workbench.framework.context_policy import effective_policy
from workbench.project_workflows.models import (
    NodeBinding,
    NodeRun,
    NodeSubmission,
    ProjectWorkflow,
    ProjectWorkflowRun,
)
from workbench.project_workflows.setup import task
from workbench.runtime.models import AgentRun, Artifact, IssueRun, RunStep

MARKER = "workflow_reused_node_ids"
LINEAGE_LIMIT = 256
DEPTH_LIMIT = 64


def invalid(cause):
    return DomainError(
        "reuse_source_changed",
        "沿用成果的来源、读取权限或固定版本已变化，请重新确认复审范围",
        409,
        {"cause": cause},
    )


class ReuseLineage:
    def __init__(self, db, project_id, store):
        self.db = db
        self.project_id = project_id
        self.store = store
        self.blobs = BlobStore.from_artifacts(store.root) if store else None
        self.checked = set()
        self.active = set()

    def check_once(self, kind, identity, validate):
        key = (kind, identity)
        if key in self.checked:
            return
        if (
            key in self.active
            or len(self.active) >= DEPTH_LIMIT
            or len(self.checked) + len(self.active) >= LINEAGE_LIMIT
        ):
            raise invalid("lineage_limit")
        self.active.add(key)
        validate()
        self.active.remove(key)
        self.checked.add(key)

    def task(self, identity):
        return task(self.db, self.project_id, identity)

    def node(self, identity):
        self.check_once("node", identity, lambda: self.validate_node(identity))

    def validate_node(self, identity):
        node = self.db.get(NodeRun, identity)
        if not node or node.status != "succeeded" or not node.output_artifact_id:
            raise invalid("node_unavailable")
        run = self.db.get(ProjectWorkflowRun, node.run_id)
        flow = self.db.get(ProjectWorkflow, run.project_workflow_id) if run else None
        if not flow or flow.project_id != self.project_id:
            raise invalid("node_scope")
        item = self.task(node.conversation_id)
        if node.reused_from_node_run_id:
            frozen = next(
                (
                    row.get("reuse")
                    for row in run.snapshot.get("change_plan", {}).get("nodes", [])
                    if row.get("key") == node.node_key
                ),
                None,
            )
            if (
                not frozen
                or frozen.get("origin_node_run_id") != node.reused_from_node_run_id
                or frozen.get("artifact_id") != node.output_artifact_id
                or not frozen.get("content_hash")
            ):
                raise invalid("origin_snapshot_changed")
            self.artifact(node.output_artifact_id, item, frozen["content_hash"])
            origin = self.db.get(NodeRun, node.reused_from_node_run_id)
            expected = (node.node_key, node.conversation_id, node.output_artifact_id)
            if (
                not origin
                or origin.reused_from_node_run_id
                or origin.run_id == node.run_id
                or (origin.node_key, origin.conversation_id, origin.output_artifact_id) != expected
            ):
                raise invalid("origin_changed")
            origin_run = self.db.get(ProjectWorkflowRun, origin.run_id)
            if (
                not origin_run
                or origin_run.id != frozen.get("origin_run_id")
                or origin_run.project_workflow_id != run.project_workflow_id
            ):
                raise invalid("origin_scope")
            self.node(origin.id)
            return
        self.artifact(node.output_artifact_id, item)
        execution = (
            self.db.get(ConversationExecution, node.execution_id) if node.execution_id else None
        )
        actual = execution_run(self.db, execution)
        artifact = self.db.get(Artifact, node.output_artifact_id)
        step = self.db.get(RunStep, artifact.producer_step_id)
        if (
            not run.finished_at
            or not execution
            or not actual
            or actual.status != "succeeded"
            or actual.conversation_id != item.id
            or actual.manifest.get("project_workflow_run_id") != run.id
            or artifact.issue_run_id != actual.id
            or not artifact.is_current
            or artifact.validation.get("human_review") not in (None, "pending")
            or artifact.validation.get("reviews")
            or step.key != node.node_key
            or step.status != "succeeded"
        ):
            raise invalid("origin_unverified")
        self.check_actor(actual, step)

        selected = run.snapshot.get("nodes", {}).get(node.node_key, {}).get("static", {})
        definition = next(
            (
                spec
                for spec in run.snapshot.get("definition", {}).get("nodes", [])
                if spec["key"] == node.node_key
            ),
            None,
        )
        bindings = list(self.db.scalars(select(NodeBinding).filter_by(node_run_id=node.id)))
        if not definition or set(definition.get("inputs", {})) != {b.input_key for b in bindings}:
            raise invalid("binding_unverified")
        for binding in bindings:
            self.validate_binding(binding, selected.get(binding.input_key), item)
        for identity in actual.manifest.get("inputs", {}).get(MARKER, []):
            self.node(identity)

    def check_actor(self, run, step):
        participant = self.db.scalar(
            select(AgentRun).filter_by(issue_run_id=run.id, slot=step.slot)
        )
        version = self.db.get(AgentVersion, participant.agent_version_id) if participant else None
        actor = self.db.get(Agent, version.agent_id) if version else None
        if not actor or actor.deleted_at is not None:
            raise invalid("actor_retired")
        channel_snapshot = participant.snapshot.get("channel")
        if channel_snapshot:
            channel = self.db.get(Channel, channel_snapshot["id"])
            if not channel or not channel.enabled:
                raise invalid("model_unavailable")
        skill_records = participant.snapshot.get("skills")
        if not isinstance(skill_records, list):
            raise invalid("skills_unverified")
        actual = check_skills(self.db, [entry["id"] for entry in skill_records])
        if any(
            row.content_hash != saved.get("content_hash")
            or row.package_hash != saved.get("package_hash")
            for row, saved in zip(actual, skill_records, strict=True)
        ):
            raise invalid("skill_changed")

    def validate_binding(self, binding, selected, target):
        source = binding.source or {}
        kind, identity = source.get("kind"), source.get("id")
        if not identity or not binding.content_hash:
            raise invalid("binding_unverified")
        upstream = (
            self.db.get(NodeRun, binding.upstream_node_id) if binding.upstream_node_id else None
        )
        if binding.upstream_node_id and not upstream:
            raise invalid("upstream_unavailable")
        if upstream:
            owner = self.db.get(NodeRun, binding.node_run_id)
            if upstream.run_id != owner.run_id or upstream.status != "succeeded":
                raise invalid("upstream_changed")
            self.task(upstream.conversation_id)
        elif (
            not selected
            or selected.get("kind") != kind
            or selected.get("id") != identity
            or selected.get("content_hash") != binding.content_hash
        ):
            raise invalid("static_binding_changed")
        if kind == "artifact":
            if identity != binding.artifact_id or (
                upstream and upstream.output_artifact_id != identity
            ):
                raise invalid("artifact_binding_changed")
            self.artifact(identity, target, binding.content_hash)
            if upstream and upstream.reused_from_node_run_id:
                self.node(upstream.id)
        elif kind == "material" and not upstream:
            self.material(identity, binding.content_hash)
        elif kind == "attachment" and not upstream:
            if any(
                source.get(key) != selected.get(key)
                for key in ("version_id", "representation_id", "selector", "include_images")
            ):
                raise invalid("attachment_binding_changed")
            self.attachment(selected)
        elif kind == "human_input" and upstream and identity == binding.submission_id:
            submission = self.human_input(identity, binding.content_hash)
            if submission.node_run_id != upstream.id:
                raise invalid("submission_changed")
        else:
            raise invalid("binding_unverified")

    def artifact(self, identity, target, expected=None):
        artifact = self.db.get(Artifact, identity) if identity else None
        if not artifact or (expected is not None and artifact.content_hash != expected):
            raise invalid("artifact_changed")
        self.check_once("artifact", identity, lambda: self.validate_artifact(artifact, target))

    def validate_artifact(self, artifact, target):
        from workbench.project_workflows.preflight import check_artifact

        producer = self.db.get(IssueRun, artifact.issue_run_id)
        self.task(producer.conversation_id)
        check_artifact(self.db, artifact.id, target)
        if self.store:
            self.store.read(artifact)
        # The directly declared provenance carries the expected digest even if a
        # user subsequently selects another version in a later workflow.
        inputs = producer.manifest.get("inputs", {})
        step = self.db.get(RunStep, artifact.producer_step_id)
        definition = next(
            (
                step_def
                for step_def in producer.manifest.get("steps", [])
                if step_def["key"] == step.key
            ),
            {},
        )
        scope = effective_policy(inputs, definition).reference_ids
        for reference in inputs.get("references", []):
            kind, identity = reference.get("kind"), reference.get("id")
            if scope is not None and identity not in scope:
                continue
            if kind == "artifact":
                if not reference.get("content_hash"):
                    raise invalid("artifact_proof_missing")
                self.artifact(identity, target, reference.get("content_hash"))
            elif kind == "material":
                self.material(identity, reference.get("content_hash"))
            elif kind == "workflow_input":
                self.human_input(identity, reference.get("content_hash"))
            elif kind == "message":
                # Explicit quoted messages can contain diagnostic or private context.
                from workbench.resources.scopes import require_message

                message = self.db.get(Message, identity) if identity else None
                if not message or fingerprint(message.content) != reference.get("content_hash"):
                    raise invalid("quote_changed")
                self.task(message.conversation_id)
                require_message(self.db, message, target.id, set())
        for ref in inputs.get("attachment_refs", []):
            if scope is None or ref.get("attachment_id") in scope:
                self.attachment(ref)
        for identity in dict.fromkeys([*artifact.input_refs, *(producer.bound_input_ids or [])]):
            self.artifact(identity, target)
        for identity in inputs.get(MARKER, []):
            self.node(identity)

    def human_input(self, identity, expected):
        submission = self.db.get(NodeSubmission, identity) if identity else None
        values = submission.data.get("values") if submission else None
        if (
            not submission
            or submission.kind != "input"
            or not expected
            or not isinstance(values, dict)
            or submission.content_hash != expected
            or fingerprint(values) != expected
        ):
            raise invalid("submission_changed")
        self.task(self.db.get(NodeRun, submission.node_run_id).conversation_id)
        return submission

    def material(self, identity, expected):
        material = self.db.get(Material, identity) if identity else None
        if not material or not expected or material.content_hash != expected:
            raise invalid("material_changed")
        self.task(material.conversation_id)
        if self.store:
            self.check_once("material", identity, lambda: self.store.read(material))

    def attachment(self, ref):
        identity = ref.get("attachment_id")
        version_id, representation_id = ref.get("version_id"), ref.get("representation_id")
        if not identity or not version_id or not representation_id or not ref.get("frozen"):
            raise invalid("attachment_unverified")
        authorization = [
            ref.get(key)
            for key in (
                "attachment_id",
                "version_id",
                "representation_id",
                "selector",
                "include_images",
                "sha256",
                "representation_sha256",
                "source_conversation_id",
            )
        ]
        self.check_once(
            "attachment", fingerprint(authorization), lambda: self.validate_attachment(ref)
        )

    def validate_attachment(self, ref):
        attachment, version = get_version(self.db, ref["attachment_id"], ref["version_id"])
        representation = self.db.get(AttachmentRepresentation, ref["representation_id"])
        self.task(attachment.conversation_id)
        if (
            not representation
            or representation.version_id != version.id
            or representation.status not in READABLE
            or version.sha256 != ref.get("sha256")
            or attachment.conversation_id != ref.get("source_conversation_id")
            or representation.sha256 != ref.get("representation_sha256")
        ):
            raise invalid("attachment_changed")
        if self.blobs:
            self.blobs.verified_path(
                version.storage_key, version.sha256, max_bytes=MAX_UPLOAD_BYTES
            )
            selected = read_frozen(self.db, self.blobs, ref, limit=1, max_chars=1)
            for asset in selected["assets"]:
                self.blobs.verified_path(
                    asset["storage_key"], asset["sha256"], max_bytes=MAX_IMAGE_BYTES
                )


def guard_reused_nodes(db, project_id, node_ids, *, store=None):
    if not node_ids:
        return
    if not project_id:
        raise invalid("project_unverified")
    lineage = ReuseLineage(db, project_id, store)
    try:
        for identity in dict.fromkeys(node_ids):
            lineage.node(identity)
    except DomainError as exc:
        if exc.code == "reuse_source_changed":
            raise
        raise invalid(exc.code) from None
    except (OSError, UnicodeError):
        raise invalid("source_integrity") from None
    except (AttributeError, KeyError, TypeError, ValueError):
        # Historical ledgers may lack fields present in modern run snapshots.
        raise invalid("lineage_proof_invalid") from None


def guard_run(db, run, *, store=None):
    node_ids = list(
        db.scalars(
            select(NodeRun.id).where(
                NodeRun.run_id == run.id, NodeRun.reused_from_node_run_id.is_not(None)
            )
        )
    )
    if node_ids:
        flow = db.get(ProjectWorkflow, run.project_workflow_id)
        guard_reused_nodes(db, flow.project_id if flow else None, node_ids, store=store)
