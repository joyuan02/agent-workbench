"""Binary uploads are staged before short database transactions."""

import json
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError

from workbench.api import database
from workbench.attachments import service
from workbench.attachments.jobs import act
from workbench.attachments.locking import async_guard, guard
from workbench.attachments.models import Attachment, AttachmentVersion
from workbench.attachments.schemas import (
    AttachmentJobAction,
    AttachmentRemoval,
    AttachmentSearch,
    AttachmentSearchRead,
    ParseOptions,
)
from workbench.attachments.store import (
    CONVERTED_DOCX_MIME,
    IMAGE_ASSET_MIMES,
    MAX_IMAGE_BYTES,
    MAX_UPLOAD_BYTES,
)
from workbench.common import new_id
from workbench.db import Database
from workbench.errors import DomainError, NotFound

router = APIRouter(tags=["attachments"])
DatabaseDep = Annotated[Database, Depends(database)]


@router.get("/messages/{message_id}/attachment-evidence")
def reading_evidence(
    message_id: str,
    db: DatabaseDep,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=25)] = 25,
):
    from .evidence import reading_records

    with db.transaction() as session:
        return reading_records(session, message_id, cursor=cursor, limit=limit)


@router.get("/messages/{message_id}/attachment-citations/{citation_id}")
def quoted_source(message_id: str, citation_id: str, request: Request, db: DatabaseDep):
    from .evidence import citation_detail

    with db.transaction() as session:
        return citation_detail(session, request.app.state.attachments, message_id, citation_id)


@router.get("/messages/{message_id}/attachment-evidence/{record_id}/coverage")
def reading_coverage(
    message_id: str,
    record_id: str,
    request: Request,
    db: DatabaseDep,
    offset: Annotated[int, Query(ge=0, le=50000)] = 0,
):
    from .evidence import step_coverage

    with db.transaction() as session:
        return step_coverage(
            session, request.app.state.attachments, message_id, record_id, offset=offset
        )


@router.get("/attachment-environment")
def environment(request: Request, refresh: bool = False):
    from .environment import inspect_environment

    return inspect_environment(request.app.state.settings, refresh=refresh)


@router.post("/conversations/{conversation_id}/attachments/search")
def search_attachments(
    conversation_id: str, data: AttachmentSearch, request: Request, db: DatabaseDep
):
    from .context import source_id
    from .search import search

    with db.transaction() as session:
        refs = service.freeze_refs(
            session, conversation_id, data.attachment_refs, request.app.state.attachments
        )
        return search(
            session,
            request.app.state.attachments,
            [{"id": source_id(ref), "frozen_ref": ref} for ref in refs],
            data.query,
            data.limit,
        )


@router.post("/conversations/{conversation_id}/attachments/search-read")
def search_read(
    conversation_id: str, data: AttachmentSearchRead, request: Request, db: DatabaseDep
):
    with db.transaction() as session:
        refs = service.freeze_refs(
            session, conversation_id, [data.attachment_ref], request.app.state.attachments
        )
        return service.read_frozen(
            session,
            request.app.state.attachments,
            refs[0],
            cursor=data.cursor,
            selector=data.selector.model_dump(exclude_none=True),
            limit=1,
            max_chars=2000,
        )


@router.post("/conversations/{conversation_id}/attachments", status_code=201)
async def upload(
    conversation_id: str,
    request: Request,
    db: DatabaseDep,
    file: Annotated[UploadFile, File()],
    options: Annotated[str, Form()] = "{}",
    attachment_id: Annotated[str | None, Form()] = None,
    expected_version: Annotated[int | None, Form()] = None,
    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=120)] = None,
):
    try:
        name = file.filename or ""
        _format, mime = service.filename_info(name)
        try:
            parsed_options = ParseOptions.model_validate_json(options)
        except ValidationError:
            raise DomainError("attachment_options", "附件解析选项无效") from None
        with db.transaction() as session:
            service.source_conversation(session, conversation_id, writable=True)
        async with async_guard(request.app.state.attachments.root):
            blob = await request.app.state.attachments.ingest(
                file, max_bytes=MAX_IMAGE_BYTES if mime.startswith("image/") else MAX_UPLOAD_BYTES
            )
            with db.transaction() as session:
                attachment, version = service.create_version(
                    session,
                    conversation_id,
                    name,
                    blob,
                    (
                        {
                            k: v
                            for k, v in parsed_options.model_dump().items()
                            if k != "office_preview" or v is True
                        }
                    ),
                    idempotency_key or new_id(),
                    attachment_id=attachment_id,
                    expected_version=expected_version,
                )
                return {
                    **service.describe_version(session, attachment, version),
                    "reused": getattr(version, "_upload_reused", False),
                }
    finally:
        await file.close()


@router.get("/conversations/{conversation_id}/attachments")
def list_attachments(conversation_id: str, request: Request, db: DatabaseDep):
    with db.transaction() as session:
        return service.list_versions(session, conversation_id, request.app.state.attachments)


@router.post("/attachments/{attachment_id}/removal")
def remove_attachment(
    attachment_id: str, data: AttachmentRemoval, request: Request, db: DatabaseDep
):
    from .lifecycle import remove

    store = request.app.state.attachments
    with guard(store.root), db.transaction() as session:
        return remove(session, store, attachment_id, data)


@router.get("/attachments/{attachment_id}/lifecycle")
def lifecycle(attachment_id: str, db: DatabaseDep):
    with db.transaction() as session:
        item = session.get(Attachment, attachment_id)
        if item is None:
            raise NotFound("附件")
        service.source_conversation(session, item.conversation_id)
        return {"id": item.id, "state": item.state, "revision": item.revision}


@router.get("/attachments/{attachment_id}/versions/{version}")
def version_status(attachment_id: str, version: int, request: Request, db: DatabaseDep):
    with db.transaction() as session:
        attachment, record = service.get_version(session, attachment_id, version)
        return service.describe_version(session, attachment, record, request.app.state.attachments)


@router.get("/attachments/{attachment_id}/versions/{version}/original")
def original(attachment_id: str, version: int, request: Request, db: DatabaseDep):
    with db.transaction() as session:
        attachment, record = service.get_version(session, attachment_id, version)
        path = request.app.state.attachments.verified_path(record.storage_key, record.sha256)
        return FileResponse(
            path,
            media_type=record.mime,
            filename=record.filename,
            headers={
                "Content-Security-Policy": "sandbox",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(record.filename, safe=""),
            },
        )


@router.get(
    "/attachments/{attachment_id}/versions/{version}/representations/{representation}/manifest"
)
def manifest(
    attachment_id: str, version: int, representation: str, request: Request, db: DatabaseDep
):
    with db.transaction() as session:
        return service.manifest(
            session, request.app.state.attachments, attachment_id, version, representation
        )


@router.get(
    "/attachments/{attachment_id}/versions/{version}/representations/{representation}/content"
)
def content(
    attachment_id: str,
    version: int,
    representation: str,
    request: Request,
    db: DatabaseDep,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    selector: str = "{}",
):
    try:
        selection = json.loads(selector)
        if not isinstance(selection, dict):
            raise ValueError()
        selection = service.checked_selector(selection)
    except (ValueError, ValidationError):
        raise DomainError("attachment_selector", "附件读取范围无效") from None
    with db.transaction() as session:
        attachment, record = service.get_version(session, attachment_id, version)
        refs = service.freeze_refs(
            session,
            attachment.conversation_id,
            [
                {
                    "attachment_id": attachment.id,
                    "version_id": record.id,
                    "representation_id": representation,
                    "selector": selection,
                    "include_images": True,
                }
            ],
            request.app.state.attachments,
        )
        return service.read_frozen(
            session, request.app.state.attachments, refs[0], cursor=cursor, limit=limit
        )


@router.get(
    "/attachments/{attachment_id}/versions/{version}/representations/{representation}/assets/{asset_id}"
)
def asset(
    attachment_id: str,
    version: int,
    representation: str,
    asset_id: str,
    request: Request,
    db: DatabaseDep,
):
    with db.transaction() as session:
        _attachment, _record, _representation, data = service.resolve_representation(
            session, attachment_id, version, representation, request.app.state.attachments
        )
        selected = next(
            (
                item
                for item in data.get("assets", [])
                if item.get("asset_id", item.get("id")) == asset_id
            ),
            None,
        )
        if selected is None:
            raise NotFound("附件预览资源")
        mime = selected.get("mime", "application/octet-stream")
        converted = selected.get("kind") == "converted_document" and mime == CONVERTED_DOCX_MIME
        path = request.app.state.attachments.verified_path(
            selected["storage_key"],
            selected["sha256"],
            max_bytes=MAX_UPLOAD_BYTES if converted else MAX_IMAGE_BYTES,
        )
        if not converted and mime not in IMAGE_ASSET_MIMES:
            mime = "application/octet-stream"
        return FileResponse(
            path,
            media_type=mime,
            filename=f"converted-{asset_id}.docx" if converted else None,
            headers={
                "Content-Security-Policy": "sandbox",
                "X-Content-Type-Options": "nosniff",
            },
        )


@router.post("/attachment-jobs/{job_id}/actions")
def job_action(job_id: str, data: AttachmentJobAction, request: Request, db: DatabaseDep):
    with db.transaction() as session:
        job = act(session, job_id, data)
        version = session.get(AttachmentVersion, job.version_id)
        attachment = session.get(Attachment, version.attachment_id)
        return {
            **service.job_view(job),
            "version": service.describe_version(
                session, attachment, version, request.app.state.attachments
            ),
        }
