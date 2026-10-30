"""Freeze attachment engineering inputs under a dedicated gateway namespace."""

import base64
import json
import re

from workbench.errors import DomainError

MAX_GATEWAY_FILE = 1024 * 1024


def stream_inputs(database, settings, request):
    """Version-negotiated binary inputs; originals never enter JSON tool history."""
    import hashlib
    import zipfile
    from pathlib import PurePosixPath

    from workbench.attachments.models import AttachmentVersion
    from workbench.attachments.parser_archive import validate_container
    from workbench.attachments.parsers import ParserError
    from workbench.attachments.service import read_frozen
    from workbench.attachments.store import BlobStore

    blobs = BlobStore(settings.resolved_attachment_dir())
    items = []
    total = 0

    def add(path, data, kind):
        nonlocal total
        size = data.stat().st_size if hasattr(data, "stat") else len(data)
        total += size
        if size > 50 * 1024 * 1024 or total > 100 * 1024 * 1024:
            raise DomainError("executor_attachment_limit", "工程输入超过单个50MiB或合计100MiB限制")
        if hasattr(data, "open"):
            with data.open("rb") as stream:
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
        else:
            sha = hashlib.sha256(data).hexdigest()
        items.append({"path": path, "data": data, "hash": sha, "bytes": size, "kind": kind})

    with database.transaction() as session:
        for ref in request.get("frozen_attachment_refs", []):
            root = (
                "inputs/attachments/"
                + ref["attachment_id"]
                + "/"
                + ref["version_id"]
                + "/"
                + ref["representation_id"]
                + "/"
            )
            chunks = []
            cursor = None
            while True:
                window = read_frozen(session, blobs, ref, cursor=cursor, limit=50)
                chunks.append(window["text"])
                cursor = window["next_cursor"]
                if not cursor:
                    break
            add(root + "selected.txt", "\n\n".join(chunks).encode(), "selected_text")
            add(root + "source.json", json.dumps(ref, ensure_ascii=False).encode(), "frozen_source")
            version = session.get(AttachmentVersion, ref["version_id"])
            selector = {k: v for k, v in ref.get("selector", {}).items() if v is not None}
            if not selector:
                path = blobs.verified_path(
                    version.storage_key, ref["sha256"], max_bytes=50 * 1024 * 1024
                )
                extension = ref.get("format", "bin")
                extension = extension if re.fullmatch(r"[a-z0-9]{1,15}", extension) else "bin"
                add(root + "original." + extension, path, "original")
            elif ref.get("format") == "zip" and set(selector) == {"zip_members"}:
                path = blobs.verified_path(
                    version.storage_key, ref["sha256"], max_bytes=50 * 1024 * 1024
                )
                try:
                    validate_container(path)
                except ParserError as exc:
                    raise DomainError("executor_attachment_archive", exc.message, 409) from None
                with zipfile.ZipFile(path) as archive:
                    for member in selector["zip_members"]:
                        name = PurePosixPath(member)
                        if name.is_absolute() or ".." in name.parts or "\\" in member:
                            raise DomainError("executor_attachment_scope", "归档成员路径无效")
                        item = archive.getinfo(member)
                        if item.is_dir():
                            continue
                        if item.file_size > 50 * 1024 * 1024:
                            raise DomainError(
                                "executor_attachment_limit", "归档成员超过工程输入大小限制"
                            )
                        add(
                            root + "members/" + name.as_posix(),
                            archive.read(item),
                            "selected_zip_member",
                        )
    return items


def input_files(database, settings, request):
    from workbench.attachments.models import AttachmentVersion
    from workbench.attachments.service import read_frozen
    from workbench.attachments.store import BlobStore

    refs = request.get("frozen_attachment_refs", [])
    if not refs:
        return {}
    blobs = BlobStore(settings.resolved_attachment_dir())
    files = {}

    def add(path, data, *, binary=False):
        if len(data) > MAX_GATEWAY_FILE:
            raise DomainError(
                "executor_attachment_limit",
                "当前工程执行器单文件上限为1 MiB；请缩小附件范围，普通聊天阅读不受此执行器限制",
            )
        value = {
            "content": base64.b64encode(data).decode("ascii") if binary else data.decode("utf-8"),
            "encoding": "base64" if binary else "utf-8",
        }
        if path in files and files[path] != value:
            raise DomainError(
                "executor_attachment_collision", "附件派生输入路径冲突，未覆盖既有文件"
            )
        files[path] = value

    with database.transaction() as session:
        for ref in refs:
            if not all(
                re.fullmatch(r"[a-z0-9-]{36}", ref[field])
                for field in ("attachment_id", "version_id", "representation_id")
            ):
                raise DomainError("executor_attachment_scope", "附件输入标识无效")
            root = (
                "inputs/attachments/"
                + ref["attachment_id"]
                + "/"
                + ref["version_id"]
                + "/"
                + ref["representation_id"]
                + "/"
            )
            text, cursor, total = [], None, 0
            while True:
                result = read_frozen(session, blobs, ref, cursor=cursor, limit=50)
                encoded = result.get("text", "").encode("utf-8")
                total += len(encoded) + 2
                if total > MAX_GATEWAY_FILE:
                    raise DomainError(
                        "executor_attachment_limit", "所选附件正文超过工程输入1 MiB上限，请缩小范围"
                    )
                text.append(result.get("text", ""))
                cursor = result.get("next_cursor")
                if not cursor:
                    break
            add(root + "selected.txt", "\n\n".join(text).encode("utf-8"))
            add(root + "source.json", json.dumps(ref, ensure_ascii=False).encode("utf-8"))
            # A selected page/range never grants the entire binary original.
            if not any(value is not None for value in ref.get("selector", {}).values()):
                version = session.get(AttachmentVersion, ref["version_id"])
                if version.size > MAX_GATEWAY_FILE:
                    raise DomainError(
                        "executor_attachment_limit",
                        "当前工程执行器单原件上限为1 MiB，请选择页或段落读取",
                    )
                data = blobs.read_bytes(
                    version.storage_key, ref["sha256"], max_bytes=MAX_GATEWAY_FILE
                )
                extension = ref.get("format", "bin")
                extension = extension if re.fullmatch(r"[a-z0-9]{1,15}", extension) else "bin"
                add(root + "original." + extension, data, binary=True)
    return files
