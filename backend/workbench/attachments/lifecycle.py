"""Hide referenced uploads; collect only unreferenced, fenced binary content."""

import json
import re

from sqlalchemy import or_, select

from workbench.common import now
from workbench.db import Base
from workbench.errors import Conflict, DomainError, NotFound
from workbench.issues.service import lock_graph

from .models import Attachment, AttachmentJob, AttachmentRepresentation, AttachmentVersion

UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
BLOB = re.compile(r"[0-9a-f]{64}\.blob")
HASH = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")


def external_mentions(session):
    """Unknown/nested persistent references retain data; attachment internals do not."""
    identities, blobs = set(), set()
    for mapper in Base.registry.mappers:
        if mapper.local_table.name.startswith("attachment"):
            continue
        for row in session.execute(select(*mapper.columns)):
            for value in row:
                text = json.dumps(value, default=str, ensure_ascii=False)
                identities.update(UUID.findall(text))
                blobs.update(BLOB.findall(text))
                blobs.update(value + ".blob" for value in HASH.findall(text))
    return identities, blobs


def is_referenced(session, attachment, mentions=None):
    identities = mentions if mentions is not None else external_mentions(session)[0]
    versions = list(
        session.scalars(
            select(AttachmentVersion.id).where(AttachmentVersion.attachment_id == attachment.id)
        )
    )
    representations = session.scalars(
        select(AttachmentRepresentation.id).where(AttachmentRepresentation.version_id.in_(versions))
    )
    return bool({attachment.id, *versions, *representations} & identities)


def remove(session, store, identity, data):
    from .service import source_conversation

    lock_graph(session)
    attachment = session.get(Attachment, identity)
    if attachment is None:
        raise NotFound("附件")
    source_conversation(session, attachment.conversation_id, writable=True)
    if attachment.revision != data.expected_revision or attachment.state != "active":
        raise Conflict("附件状态已变化，请刷新后重试")
    referenced = is_referenced(session, attachment)
    if data.action == "delete" and referenced:
        raise DomainError(
            "attachment_referenced",
            "附件已被历史消息或任务引用，请选择从列表移除以保留历史来源",
            409,
        )
    if data.action == "delete":
        try:
            attachment.cleanup_keys = sorted(keys_for(session, store, attachment))
        except (DomainError, ValueError, KeyError, OSError):
            raise DomainError(
                "attachment_cleanup_unavailable",
                "附件来源校验失败，暂不能安全删除；可选择从列表移除",
                409,
            ) from None
    attachment.state = "hidden" if referenced or data.action == "hide" else "deleting"
    attachment.removed_at = now()
    attachment.revision += 1
    if attachment.state == "deleting":
        versions = select(AttachmentVersion.id).where(AttachmentVersion.attachment_id == identity)
        for job in session.scalars(
            select(AttachmentJob).where(AttachmentJob.version_id.in_(versions))
        ):
            if job.status == "queued":
                job.status, job.finished_at = "cancelled", now()
            elif job.status == "running":
                job.status = "cancel_requested"
            job.revision += 1
    session.flush()
    return {
        "id": identity,
        "state": attachment.state,
        "revision": attachment.revision,
        "history_retained": attachment.state == "hidden",
    }


def keys_for(session, store, attachment):
    keys = set()
    versions = list(
        session.scalars(
            select(AttachmentVersion).where(AttachmentVersion.attachment_id == attachment.id)
        )
    )
    for version in versions:
        keys.add(version.storage_key)
        for representation in session.scalars(
            select(AttachmentRepresentation).where(
                AttachmentRepresentation.version_id == version.id
            )
        ):
            keys.add(representation.storage_key)
            document = json.loads(
                store.read_bytes(
                    representation.storage_key, representation.sha256, max_bytes=64 * 1024 * 1024
                )
            )
            keys.update(asset["storage_key"] for asset in document.get("assets", []))
    return keys


def collect(session, store):
    """Caller holds the CAS lock, then the DB write lock, until commit."""
    lock_graph(session)
    pending = list(session.scalars(select(Attachment).where(Attachment.state == "deleting")))
    if not pending:
        return 0
    identities, protected = external_mentions(session)
    protected.update(
        session.scalars(
            select(AttachmentVersion.storage_key)
            .join(AttachmentJob, AttachmentJob.version_id == AttachmentVersion.id)
            .where(
                or_(
                    AttachmentJob.status.in_(("queued", "running", "cancel_requested")),
                    AttachmentJob.cleanup_until > now(),
                )
            )
        )
    )
    try:
        for other in session.scalars(
            select(Attachment).where(Attachment.state.in_(("active", "hidden")))
        ):
            protected.update(keys_for(session, store, other))
    except (DomainError, ValueError, KeyError, OSError):
        return 0  # Unknown manifests retain all candidates instead of guessing.
    completed = 0
    for attachment in pending:
        if is_referenced(session, attachment, identities):
            attachment.state = "hidden"
            continue
        version_ids = select(AttachmentVersion.id).where(
            AttachmentVersion.attachment_id == attachment.id
        )
        jobs = list(
            session.scalars(select(AttachmentJob).where(AttachmentJob.version_id.in_(version_ids)))
        )
        if any(
            job.status in {"queued", "running", "cancel_requested"}
            or (job.cleanup_until or 0) > now()
            for job in jobs
        ):
            continue
        try:
            keys = set(attachment.cleanup_keys)
            # Validate every path before removing any candidate.
            paths = [store._path(key) for key in keys - protected]
            for path in paths:
                path.unlink(missing_ok=True)
        except (DomainError, ValueError, KeyError, OSError):
            continue
        attachment.state = "deleted"
        completed += 1
    session.flush()
    return completed
