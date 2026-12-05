"""Desktop-only folder authorization and explicit project attachment imports."""

import hashlib
import hmac
import os
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from workbench import desktop_files as folders
from workbench.api import database
from workbench.attachments import service
from workbench.attachments.locking import guard
from workbench.attachments.models import Attachment, AttachmentVersion
from workbench.common import StrictModel, new_id
from workbench.db import Database
from workbench.errors import DomainError, NotFound
from workbench.issues.service import lock_graph
from workbench.projects.service import get_project

router = APIRouter(prefix="/desktop/folders", tags=["desktop"])
DatabaseDep = Annotated[Database, Depends(database)]
ProjectId = Annotated[str, StringConstraints(min_length=1, max_length=36)]
EntryId = Annotated[str, StringConstraints(min_length=1, max_length=4096)]


class FolderGrant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: ProjectId
    path: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    include_subdirectories: bool = False


class FolderImport(StrictModel):
    conversation_id: ProjectId
    entries: list[EntryId] = Field(min_length=1, max_length=20)


def _desktop_secret(request):
    settings = request.app.state.settings
    try:
        local = bool(request.client and ip_address(request.client.host).is_loopback)
    except ValueError:
        local = False
    secret = settings.desktop_bridge_token.get_secret_value().encode()
    if (
        not local
        or not settings.desktop_port
        or not secret
        or not settings.api_token.get_secret_value()
    ):
        raise NotFound("桌面文件夹功能")
    return secret


def _folder(session, folder_id):
    folder = session.get(folders.DesktopFolder, folder_id)
    if not folder:
        raise NotFound("已授权文件夹")
    return folder


def _check_destination(session, folder, conversation_id):
    get_project(session, folder.project_id, writable=True)
    conversation = service.source_conversation(session, conversation_id, writable=True)
    if conversation.kind != "workspace" or conversation.project_id != folder.project_id:
        raise DomainError("desktop_folder_scope", "只能导入到授权项目内的工作区任务", 403)


@router.post("", status_code=201)
def grant(
    data: FolderGrant,
    request: Request,
    db: DatabaseDep,
    native_secret: Annotated[str | None, Header(alias="X-MAC-Desktop-Bridge")] = None,
):
    secret = _desktop_secret(request)
    if not native_secret or not hmac.compare_digest(secret, native_secret.encode()):
        raise DomainError("desktop_folder_picker", "请在桌面应用中选择授权文件夹", 403)
    private_dir = request.app.state.settings.resolved_artifact_dir().parent
    root, identity = folders.prepare_root(data.path, private_dir)
    with db.transaction() as session:
        lock_graph(session)
        get_project(session, data.project_id, writable=True)
        folder = session.scalar(
            select(folders.DesktopFolder).where(
                folders.DesktopFolder.project_id == data.project_id,
                folders.DesktopFolder.path == str(root),
            )
        )
        if not folder:
            folder = folders.DesktopFolder(
                id=new_id(),
                project_id=data.project_id,
                path=str(root),
            )
            session.add(folder)
        folder.root_identity = identity
        folder.include_subdirectories = data.include_subdirectories
        return folders.describe(folder)


@router.get("")
def list_folders(project_id: ProjectId, request: Request, db: DatabaseDep):
    _desktop_secret(request)
    with db.transaction() as session:
        get_project(session, project_id)
        return [
            folders.describe(folder)
            for folder in session.scalars(
                select(folders.DesktopFolder)
                .where(folders.DesktopFolder.project_id == project_id)
                .order_by(folders.DesktopFolder.path, folders.DesktopFolder.id)
            )
        ]


@router.get("/{folder_id}/files")
def list_files(folder_id: str, request: Request, db: DatabaseDep):
    secret = _desktop_secret(request)
    with db.transaction() as session:
        folder = _folder(session, folder_id)
        get_project(session, folder.project_id, writable=True)
    return folders.list_files(folder, secret)


@router.delete("/{folder_id}", status_code=204)
def revoke(folder_id: str, request: Request, db: DatabaseDep):
    _desktop_secret(request)
    with db.transaction() as session:
        lock_graph(session)
        session.delete(_folder(session, folder_id))


def _stage_files(folder, entries, secret, directory):
    total = 0
    staged = []
    selections = dict(folders.read_entry(folder, token, secret) for token in entries)
    for index, (relative, metadata) in enumerate(selections.items()):
        temporary = directory / str(index)
        digest = hashlib.sha256()
        size = 0
        with folders.open_selected(folder, relative, metadata) as (source, maximum):
            with temporary.open("xb") as target:
                while chunk := source.read(256 * 1024):
                    size += len(chunk)
                    total += len(chunk)
                    if size > maximum or total > folders.MAX_BATCH_BYTES:
                        raise DomainError("desktop_import_size", "所选文件超过导入大小上限", 413)
                    digest.update(chunk)
                    target.write(chunk)
                target.flush()
                os.fsync(target.fileno())
        if not size:
            raise DomainError("desktop_import_size", "不能导入空文件", 413)
        staged.append((relative, temporary, digest.hexdigest(), size))
    return staged


def _import_snapshot(session, store, folder_id, destination, relative, temp, sha256, size):
    identity = hashlib.sha256(os.path.normcase(relative.as_posix()).encode()).hexdigest()
    key = (folder_id, destination, identity)
    binding = session.get(folders.DesktopFileBinding, key)
    attachment = session.get(Attachment, binding.attachment_id) if binding else None
    current = None
    if attachment and attachment.state == "active":
        current = session.scalar(
            select(AttachmentVersion)
            .where(AttachmentVersion.attachment_id == attachment.id)
            .order_by(AttachmentVersion.version.desc())
            .limit(1)
        )
    _, storage_key = store.commit_file(temp, sha256, size)
    reused = bool(current and current.sha256 == sha256)
    if not reused:
        attachment, current = service.create_version(
            session,
            destination,
            relative.name,
            {"sha256": sha256, "storage_key": storage_key, "size": size},
            {},
            new_id(),
            attachment_id=attachment.id if current else None,
            expected_version=current.version if current else None,
            deduplicate=False,
        )
        if binding is None:
            session.add(
                folders.DesktopFileBinding(
                    folder_id=folder_id,
                    conversation_id=destination,
                    path_hash=identity,
                    attachment_id=attachment.id,
                )
            )
        else:
            binding.attachment_id = attachment.id
    return {**service.describe_version(session, attachment, current), "reused": reused}


@router.post("/{folder_id}/import", status_code=201)
def import_files(folder_id: str, data: FolderImport, request: Request, db: DatabaseDep):
    secret = _desktop_secret(request)
    store = request.app.state.attachments
    with db.transaction() as session:
        folder = _folder(session, folder_id)
        _check_destination(session, folder, data.conversation_id)
    # Open only the explicitly selected entries. Recheck scope under the write lock
    # before publishing so revocation cannot race the attachment transaction.
    store.root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="desktop-import-", dir=store.root) as scratch:
        staged = _stage_files(folder, data.entries, secret, Path(scratch))
        with guard(store.root), db.transaction() as session:
            lock_graph(session)
            current = _folder(session, folder_id)
            _check_destination(session, current, data.conversation_id)
            if (
                current.root_identity != folder.root_identity
                or current.include_subdirectories != folder.include_subdirectories
            ):
                raise DomainError("desktop_grant_changed", "文件夹授权已变化，请重试", 409)
            return [
                _import_snapshot(session, store, folder_id, data.conversation_id, *snapshot)
                for snapshot in staged
            ]
