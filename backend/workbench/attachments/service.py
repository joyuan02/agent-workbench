"""Owner attachment APIs and exact frozen-source reads share the same checks."""

import base64
import json
import re
from pathlib import PurePath

from pydantic import ValidationError
from sqlalchemy import func, select

from workbench.attachments.models import (
    Attachment,
    AttachmentJob,
    AttachmentRepresentation,
    AttachmentUpload,
    AttachmentVersion,
)
from workbench.attachments.schemas import AttachmentRef, AttachmentSelector, ParseOptions
from workbench.attachments.store import MAX_IMAGE_BYTES, MAX_UPLOAD_BYTES
from workbench.attachments.validation import validate_document
from workbench.common import fingerprint
from workbench.conversations.models import Conversation
from workbench.errors import Conflict, DomainError, NotFound
from workbench.issues.identity import assert_available
from workbench.issues.service import lock_graph

FORMATS = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".zip": "application/zip",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".json": "application/json",
    ".py": "text/x-python",
    ".js": "text/javascript",
    ".ts": "text/plain",
    ".tsx": "text/plain",
    ".yaml": "text/yaml",
    ".yml": "text/yaml",
    ".xml": "application/xml",
    ".html": "text/html",
    ".css": "text/css",
    ".log": "text/plain",
}
READABLE = {"ready", "partial"}
RUNNING = {"queued", "running", "cancel_requested"}


def filename_info(name):
    if (
        not isinstance(name, str)
        or not name
        or len(name) > 200
        or any(c in name for c in ("/", "\\", ":", "\x00"))
        or any(ord(c) < 32 for c in name)
        or name.endswith((" ", "."))
    ):
        raise DomainError("attachment_name", "文件名无效")
    suffix = PurePath(name).suffix.lower()
    if suffix not in FORMATS:
        raise DomainError("attachment_format", "此附件格式尚未支持", 415)
    return suffix[1:], FORMATS[suffix]


def source_conversation(session, identity, *, writable=False):
    item = session.get(Conversation, identity)
    if item is None:
        raise NotFound("附件所属会话")
    assert_available(session, item)
    if writable and item.archived:
        raise Conflict("请先恢复已归档的会话")
    return item


def get_version(session, attachment_id, version):
    attachment = session.get(Attachment, attachment_id)
    if attachment is None or attachment.state in {"deleting", "deleted"}:
        raise NotFound("附件")
    source_conversation(session, attachment.conversation_id)
    if isinstance(version, int):
        record = session.scalar(
            select(AttachmentVersion).where(
                AttachmentVersion.attachment_id == attachment_id,
                AttachmentVersion.version == version,
            )
        )
    else:
        record = session.get(AttachmentVersion, version)
    if record is None or record.attachment_id != attachment_id:
        raise NotFound("附件版本")
    return attachment, record


def job_view(job):
    return {
        "id": job.id,
        "revision": job.revision,
        "status": job.status,
        "attempt": job.attempt,
        "representation_id": job.representation_id,
        "error": {"code": job.error_code, "message": job.error_message} if job.error_code else None,
    }


def representation_data(store, representation):
    try:
        result = json.loads(
            store.read_bytes(
                representation.storage_key, representation.sha256, max_bytes=64 * 1024 * 1024
            )
        )
    except (ValueError, UnicodeError):
        raise DomainError("attachment_integrity", "附件派生结构校验失败", 409) from None
    if not isinstance(result, dict) or not isinstance(result.get("segments"), list):
        raise DomainError("attachment_integrity", "附件派生结构无效", 409)
    validate_document(result)
    return result


def describe_version(session, attachment, version, store=None, *, mentions=None):
    from .lifecycle import is_referenced

    job = session.scalar(
        select(AttachmentJob)
        .where(AttachmentJob.version_id == version.id)
        .order_by(AttachmentJob.created_at.desc(), AttachmentJob.id.desc())
    )
    representation = (
        session.get(AttachmentRepresentation, version.current_representation_id)
        if version.current_representation_id
        else None
    )
    status = (
        job.status
        if job and job.status in RUNNING | {"cancelled"}
        else (representation.status if representation else job.status if job else "queued")
    )
    projected = None
    if representation:
        projected = {
            "id": representation.id,
            "sha256": representation.sha256,
            "status": representation.status,
            "coverage": representation.coverage,
            "warnings": representation.warnings,
            "page_count": representation.page_count,
        }
    return {
        "id": attachment.id,
        "revision": attachment.revision,
        "lifecycle": attachment.state,
        "referenced": is_referenced(session, attachment, mentions),
        "conversation_id": attachment.conversation_id,
        "name": version.filename,
        "version_id": version.id,
        "version": version.version,
        "sha256": version.sha256,
        "content_hash": version.sha256,
        "size": version.size,
        "size_bytes": version.size,
        "mime": version.mime,
        "media_type": version.mime,
        "format": version.format,
        "status": status,
        "representation": projected,
        "job": job_view(job) if job else None,
        "created_at": version.created_at,
    }


def create_version(
    session,
    conversation_id,
    name,
    blob,
    options,
    request_key,
    *,
    attachment_id=None,
    expected_version=None,
    deduplicate=True,
):
    lock_graph(session)
    source_conversation(session, conversation_id, writable=True)
    format_name, mime = filename_info(name)
    if blob["size"] > (MAX_IMAGE_BYTES if mime.startswith("image/") else MAX_UPLOAD_BYTES):
        raise DomainError("attachment_size", "图片不得超过20MiB，其他附件不得超过50MiB", 413)
    options = ParseOptions.model_validate(options).model_dump(exclude_none=True)
    digest = fingerprint(
        {
            "name": name,
            "sha256": blob["sha256"],
            "options": options,
            "attachment_id": attachment_id,
            "expected_version": expected_version,
        }
    )
    previous = session.scalar(
        select(AttachmentUpload).where(
            AttachmentUpload.conversation_id == conversation_id,
            AttachmentUpload.request_key == request_key,
        )
    )
    if previous:
        if previous.request_hash != digest:
            raise Conflict("同一上传标识不能用于不同附件")
        record = session.get(AttachmentVersion, previous.version_id)
        attachment = session.get(Attachment, record.attachment_id)
        if attachment.state != "active":
            raise Conflict("该上传对应的附件已移除，请重新选择文件上传")
        return attachment, record
    if not attachment_id and deduplicate:
        candidates = session.scalars(
            select(AttachmentVersion)
            .join(Attachment)
            .where(
                Attachment.conversation_id == conversation_id,
                Attachment.state == "active",
                AttachmentVersion.sha256 == blob["sha256"],
                AttachmentVersion.format == format_name,
            )
            .order_by(AttachmentVersion.created_at.desc())
        )
        for record in candidates:
            latest = session.scalar(
                select(func.max(AttachmentVersion.version)).where(
                    AttachmentVersion.attachment_id == record.attachment_id
                )
            )
            job = session.scalar(
                select(AttachmentJob)
                .where(AttachmentJob.version_id == record.id)
                .order_by(AttachmentJob.created_at.desc())
                .limit(1)
            )
            if record.version == latest and job and job.options_hash == fingerprint(options):
                session.add(
                    AttachmentUpload(
                        conversation_id=conversation_id,
                        request_key=request_key,
                        request_hash=digest,
                        version_id=record.id,
                    )
                )
                record._upload_reused = True
                session.flush()
                return session.get(Attachment, record.attachment_id), record
    if attachment_id:
        attachment = session.get(Attachment, attachment_id)
        if (
            not attachment
            or attachment.conversation_id != conversation_id
            or attachment.state != "active"
        ):
            raise DomainError("attachment_scope", "附件不属于当前会话", 403)
        current = session.scalar(
            select(func.max(AttachmentVersion.version)).where(
                AttachmentVersion.attachment_id == attachment.id
            )
        )
        if expected_version != current:
            raise Conflict("附件版本已变化，请刷新后重试")
        number = current + 1
    else:
        attachment = Attachment(conversation_id=conversation_id, name=name)
        session.add(attachment)
        session.flush()
        number = 1
    version = AttachmentVersion(
        attachment_id=attachment.id,
        version=number,
        filename=name,
        sha256=blob["sha256"],
        storage_key=blob["storage_key"],
        size=blob["size"],
        mime=mime,
        format=format_name,
    )
    session.add(version)
    session.flush()
    session.add(
        AttachmentJob(version_id=version.id, options=options, options_hash=fingerprint(options))
    )
    session.add(
        AttachmentUpload(
            conversation_id=conversation_id,
            request_key=request_key,
            request_hash=digest,
            version_id=version.id,
        )
    )
    session.flush()
    return attachment, version


def list_versions(session, conversation_id, store=None):
    from .lifecycle import external_mentions

    source_conversation(session, conversation_id)
    mentions = external_mentions(session)[0]
    output = []
    for attachment in session.scalars(
        select(Attachment)
        .where(Attachment.conversation_id == conversation_id, Attachment.state == "active")
        .order_by(Attachment.created_at, Attachment.id)
    ):
        version = session.scalar(
            select(AttachmentVersion)
            .where(AttachmentVersion.attachment_id == attachment.id)
            .order_by(AttachmentVersion.version.desc())
            .limit(1)
        )
        if version:
            output.append(describe_version(session, attachment, version, store, mentions=mentions))
    return output


def resolve_representation(session, attachment_id, version, representation_id, store):
    attachment, record = get_version(session, attachment_id, version)
    representation = session.get(AttachmentRepresentation, representation_id)
    if representation is None or representation.version_id != record.id:
        raise NotFound("附件派生版本")
    return attachment, record, representation, representation_data(store, representation)


def asset_views(attachment, version, representation, data):
    base = f"/api/attachments/{attachment.id}/versions/{version.version}/representations/{representation.id}"
    return [
        {
            **asset,
            "id": asset.get("asset_id", asset.get("id")),
            "url": base + "/assets/" + asset.get("asset_id", asset.get("id", "")),
        }
        for asset in data.get("assets", [])
    ]


def manifest(session, store, attachment_id, version, representation_id):
    attachment, record, representation, data = resolve_representation(
        session, attachment_id, version, representation_id, store
    )
    return {
        "attachment_id": attachment.id,
        "version_id": record.id,
        "representation_id": representation.id,
        "sha256": representation.sha256,
        "format": data.get("format", record.format),
        "page_count": data.get("page_count"),
        "segments": [
            {k: v for k, v in segment.items() if k != "text"}
            | {"text_length": len(segment.get("text", ""))}
            for segment in data["segments"]
        ],
        "assets": asset_views(attachment, record, representation, data),
        "coverage": data.get("coverage", {}),
        "warnings": data.get("warnings", []),
        "complete": data.get("complete") is True,
        "status": representation.status,
        "parser": data.get("parser", {}),
    }


_CELL = re.compile(r"^\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})$")


def cell_box(value):
    if not isinstance(value, str):
        return None
    parts = value.split(":")
    if len(parts) not in (1, 2):
        return None
    points = []
    for part in parts:
        match = _CELL.fullmatch(part)
        if not match:
            return None
        column = 0
        for char in match[1].upper():
            column = column * 26 + ord(char) - 64
        points.append((column, int(match[2])))
    a, b = points[0], points[-1]
    if a[0] > b[0] or a[1] > b[1] or b[0] > 16384 or b[1] > 1048576:
        return None
    return a[0], a[1], b[0], b[1]


def matches(segment, selector):
    locator = segment.get("locator") or {}
    if selector.get("segment_ids") is not None and segment.get("id") not in selector["segment_ids"]:
        return False
    for field, location in (("pages", "page"), ("slides", "slide")):
        if selector.get(field) is not None:
            locations = locator.get(field)
            if locations is None:
                locations = [locator.get(location)]
            if (
                not isinstance(locations, list)
                or not locations
                or not set(locations).issubset(selector[field])
            ):
                return False
    if selector.get("sheet") is not None and locator.get("sheet") != selector["sheet"]:
        return False
    if (
        selector.get("zip_members") is not None
        and locator.get("zip_member", locator.get("member")) not in selector["zip_members"]
    ):
        return False
    if selector.get("cell_range") is not None:
        if segment.get("kind") in {"image", "picture", "asset"} and not (
            locator.get("range") or locator.get("cell_range")
        ):
            return False
        wanted = cell_box(selector["cell_range"])
        actual = cell_box(locator.get("cell", locator.get("cell_range", locator.get("range"))))
        if (
            not wanted
            or not actual
            or not (
                wanted[0] <= actual[0] <= actual[2] <= wanted[2]
                and wanted[1] <= actual[1] <= actual[3] <= wanted[3]
            )
        ):
            return False
    return True


def checked_selector(value):
    try:
        selector = AttachmentSelector.model_validate(value if value is not None else {}).model_dump(
            exclude_none=True
        )
    except ValidationError:
        raise DomainError("attachment_selector", "附件读取范围无效") from None
    if "cell_range" in selector and not cell_box(selector["cell_range"]):
        raise DomainError("attachment_selector", "单元格范围无效")
    return selector


def freeze_refs(
    session, conversation_id, refs, store=None, *, require_ready=True, allowed_conversation_ids=None
):
    source_conversation(session, conversation_id)
    allowed = {conversation_id, *(allowed_conversation_ids or [])}
    output, seen, versions, bindings = [], set(), {}, {}
    for supplied in refs:
        raw = supplied.model_dump() if hasattr(supplied, "model_dump") else dict(supplied)
        try:
            data = AttachmentRef.model_validate(
                {
                    key: raw[key]
                    for key in (
                        "attachment_id",
                        "version_id",
                        "representation_id",
                        "selector",
                        "include_images",
                    )
                    if key in raw
                }
            ).model_dump()
        except ValidationError:
            raise DomainError("attachment_reference", "附件引用结构无效") from None
        identity_key = fingerprint(data)
        if identity_key in seen:
            continue
        seen.add(identity_key)
        if len(seen) > 20:
            raise DomainError("attachment_budget", "每次最多引用20份附件", 413)
        attachment, version = get_version(session, data["attachment_id"], data["version_id"])
        versions[version.id] = version.size
        if sum(versions.values()) > 100 * 1024 * 1024:
            raise DomainError("attachment_budget", "本次引用原件总大小超过100MiB", 413)
        if attachment.conversation_id not in allowed:
            raise DomainError("attachment_scope", "附件未获准用于当前会话", 403)
        if raw.get("frozen") and raw.get("sha256") != version.sha256:
            raise DomainError("attachment_integrity", "冻结附件版本已不匹配", 409)
        identity = data["representation_id"]
        if identity is None and not raw.get("frozen"):
            identity = version.current_representation_id
        representation = session.get(AttachmentRepresentation, identity) if identity else None
        if representation and representation.version_id != version.id:
            raise DomainError("attachment_scope", "派生表示不属于所选原件版本", 403)
        if identity and not representation:
            raise NotFound("附件派生版本")
        if require_ready and (not representation or representation.status not in READABLE):
            raise DomainError("attachment_not_ready", "附件尚未准备就绪，请完成解析后重新提交", 409)
        if (
            raw.get("frozen")
            and representation
            and raw.get("representation_sha256") != representation.sha256
        ):
            raise DomainError("attachment_integrity", "冻结派生版本已不匹配", 409)
        selector = checked_selector(data["selector"])
        binding_key = (version.id, identity)
        scope_hash = fingerprint({"selector": selector, "include_images": data["include_images"]})
        if binding_key in bindings:
            if bindings[binding_key] != scope_hash:
                raise DomainError(
                    "attachment_source_collision",
                    "同一附件版本请合并为一次范围选择，避免重复引用的范围或视觉模式冲突",
                    409,
                )
            continue
        bindings[binding_key] = scope_hash
        if representation and store:
            parsed = representation_data(store, representation)
            ids = {segment["id"] for segment in parsed["segments"]}
            if not set(selector.get("segment_ids", [])).issubset(ids):
                raise DomainError("attachment_selector", "选择的段落不属于此派生版本", 403)
            if selector and not any(matches(segment, selector) for segment in parsed["segments"]):
                raise DomainError("attachment_selector", "所选范围没有可读取内容", 422)
        output.append(
            {
                **data,
                "selector": selector,
                "representation_id": identity,
                "frozen": True,
                "name": version.filename,
                "sha256": version.sha256,
                "mime": version.mime,
                "size": version.size,
                "version": version.version,
                "format": version.format,
                "representation_sha256": representation.sha256 if representation else None,
                "status": representation.status if representation else "pending",
                "source_conversation_id": attachment.conversation_id,
            }
        )
    return output


def read_frozen(session, store, ref, *, cursor=None, limit=20, max_chars=16000, selector=None):
    if not isinstance(ref, dict) or not ref.get("frozen"):
        raise DomainError("attachment_scope", "读取需要本次执行的冻结附件引用", 403)
    attachment, version, representation, data = resolve_representation(
        session, ref["attachment_id"], ref["version_id"], ref.get("representation_id"), store
    )
    if version.sha256 != ref.get("sha256") or representation.sha256 != ref.get(
        "representation_sha256"
    ):
        raise DomainError("attachment_integrity", "冻结附件版本校验失败", 409)
    if data.get("original_sha256") != version.sha256:
        raise DomainError("attachment_integrity", "派生表示与原件版本不匹配", 409)
    if representation.status not in READABLE:
        raise DomainError("attachment_not_ready", "此附件派生版本尚不可读", 409)
    frozen = checked_selector(ref.get("selector"))
    requested = checked_selector(selector)
    authorized = [segment for segment in data["segments"] if matches(segment, frozen)]
    selected = [segment for segment in authorized if matches(segment, requested)]
    if requested:
        all_requested = [segment for segment in data["segments"] if matches(segment, requested)]
        if {item["id"] for item in all_requested} - {item["id"] for item in authorized}:
            raise DomainError("attachment_scope", "读取范围超出本次冻结授权", 403)
        for key in ("segment_ids", "pages", "slides", "zip_members"):
            if key in requested and key in frozen and not set(requested[key]).issubset(frozen[key]):
                raise DomainError("attachment_scope", "读取范围超出本次冻结授权", 403)
        if "sheet" in frozen and "sheet" in requested and frozen["sheet"] != requested["sheet"]:
            raise DomainError("attachment_scope", "读取工作表超出本次冻结授权", 403)
        if "cell_range" in frozen and "cell_range" in requested:
            outer, inner = cell_box(frozen["cell_range"]), cell_box(requested["cell_range"])
            if not (
                outer[0] <= inner[0] <= inner[2] <= outer[2]
                and outer[1] <= inner[1] <= inner[3] <= outer[3]
            ):
                raise DomainError("attachment_scope", "读取单元格超出本次冻结授权", 403)
    scope_hash = fingerprint({"frozen": frozen, "requested": requested})
    index, start = 0, 0
    if cursor:
        try:
            if len(cursor) > 2000:
                raise ValueError()
            position = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
            if position["hash"] != representation.sha256 or position["scope"] != scope_hash:
                raise ValueError()
            index, start = position["index"], position["start"]
            if (
                type(index) is not int
                or type(start) is not int
                or index < 0
                or start < 0
                or index > len(selected)
            ):
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise DomainError("attachment_cursor", "分页游标与附件版本或范围不匹配", 409) from None
    limit = max(1, min(int(limit), 50))
    remaining, items = max(1, min(int(max_chars), 16000)), []
    while index < len(selected) and len(items) < limit and remaining > 0:
        segment = selected[index]
        text = segment.get("text", "")
        if start > len(text):
            raise DomainError("attachment_cursor", "分页位置无效", 409)
        end = min(len(text), start + remaining)
        items.append(
            {
                **segment,
                "text": text[start:end],
                "start": start,
                "end": end,
                "complete": start == 0 and end == len(text),
            }
        )
        remaining -= end - start
        if end < len(text):
            start = end
            break
        index, start = index + 1, 0
    next_cursor = None
    if index < len(selected):
        next_cursor = (
            base64.urlsafe_b64encode(
                json.dumps(
                    {
                        "hash": representation.sha256,
                        "scope": scope_hash,
                        "index": index,
                        "start": start,
                    }
                ).encode()
            )
            .decode()
            .rstrip("=")
        )
    allowed_assets = {identity for segment in selected for identity in segment.get("asset_ids", [])}
    assets = (
        [
            asset
            for asset in asset_views(attachment, version, representation, data)
            if asset.get("asset_id", asset.get("id")) in allowed_assets
            and matches(
                {**asset, "kind": "asset"}, {k: v for k, v in frozen.items() if k != "segment_ids"}
            )
            and matches(
                {**asset, "kind": "asset"},
                {k: v for k, v in requested.items() if k != "segment_ids"},
            )
        ]
        if ref.get("include_images")
        else []
    )
    return {
        "source_id": f"attachment:{version.id}:{representation.id}",
        "attachment_id": attachment.id,
        "version_id": version.id,
        "representation_id": representation.id,
        "sha256": version.sha256,
        "representation_sha256": representation.sha256,
        "segments": items,
        "text": "\n\n".join(item["text"] for item in items),
        "next_cursor": next_cursor,
        "complete": next_cursor is None and not cursor,
        "pagination_complete": next_cursor is None and not cursor,
        "parser_complete": data.get("complete") is True,
        "parser_status": representation.status,
        "total_segments": len(selected),
        "coverage": data.get("coverage", {}),
        "warnings": data.get("warnings", []),
        "assets": assets,
    }
