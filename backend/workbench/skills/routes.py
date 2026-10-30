from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from pydantic import Field
from sqlalchemy.orm import Session

from workbench.api import database, session
from workbench.common import StrictModel
from workbench.db import Database
from workbench.skills.github import fetch_github
from workbench.skills.packages import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    checked_files,
    decode_text,
    invalid,
    packages_from_files,
    read_archive,
)
from workbench.skills.service import get_file, import_packages

router = APIRouter(prefix="/skills", tags=["skill imports"])
SessionDep = Annotated[Session, Depends(session, scope="function")]
DatabaseDep = Annotated[Database, Depends(database)]


class GitHubImport(StrictModel):
    url: str = Field(min_length=1, max_length=2000)


@router.post("/import/upload", status_code=201)
async def import_upload(
    db: DatabaseDep,
    files: Annotated[list[UploadFile], File()],
    mode: Annotated[Literal["files", "folder"], Form()] = "files",
):
    try:
        if not files or len(files) > MAX_FILES:
            raise invalid(f"请选择 1–{MAX_FILES} 个文件")
        if (
            mode == "files"
            and len(files) == 1
            and (files[0].filename or "").lower().endswith((".zip", ".skill"))
        ):
            file = files[0]
            # The request middleware already caps compressed upload bytes.
            entries = read_archive(await file.read())
            source = {"kind": "archive", "name": file.filename}
        else:
            entries = []
            total = 0
            for file in files:
                if mode == "files" and not (file.filename or "").lower().endswith(".md"):
                    raise invalid(
                        "文件导入请选择 .md，或单个 .zip / .skill；完整目录请使用文件夹导入"
                    )
                data = await file.read(MAX_FILE_BYTES + 1)
                total += len(data)
                if len(data) > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                    raise invalid("单文件不得超过 4 MiB，文件总大小不得超过 20 MiB")
                entries.append((file.filename or "", data))
            entries = checked_files(entries)
            source = {
                "kind": "folder" if mode == "folder" else "markdown",
                "name": files[0].filename or "",
            }
        # Multiple loose .md files are independent Skills; folders/archives use SKILL.md roots.
        if mode == "files" and source["kind"] == "markdown":
            packages = [
                p
                for name, data in entries.items()
                for p in packages_from_files({name: data}, source)
            ]
        else:
            packages = packages_from_files(entries, source)
        with db.transaction() as transaction:
            return import_packages(transaction, packages)
    finally:
        for file in files:
            await file.close()


@router.post("/import/github", status_code=201)
async def import_github(data: GitHubImport, db: DatabaseDep):
    files, source = await fetch_github(data.url)
    packages = packages_from_files(files, source)
    # No database transaction or write lock is held during network requests.
    with db.transaction() as transaction:
        return import_packages(transaction, packages)


@router.get("/{skill_id}/files/{file_id}")
def file_content(skill_id: str, file_id: str, db: SessionDep):
    file = get_file(db, skill_id, file_id)
    return Response(
        file.data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''"
            + quote(file.path.rsplit("/", 1)[-1], safe=""),
            "Content-Security-Policy": "sandbox",
        },
    )


@router.get("/{skill_id}/files/{file_id}/preview")
def preview_file(skill_id: str, file_id: str, db: SessionDep):
    file = get_file(db, skill_id, file_id)
    text = decode_text(file.data)
    if text is None:
        raise invalid("二进制文件请下载后查看")
    return {"content": text[:200000], "truncated": len(text) > 200000}
