"""Fenced local parsing jobs. Document conversion never holds a database transaction."""

import asyncio
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from sqlalchemy import or_, select, update

from workbench.attachments.docker_support import local_daemon, resolve_docker_cli
from workbench.attachments.locking import guard
from workbench.attachments.models import (
    Attachment,
    AttachmentJob,
    AttachmentRepresentation,
    AttachmentVersion,
)
from workbench.attachments.process_limits import create_process_limits, parser_spawn_options
from workbench.attachments.schemas import ParseOptions
from workbench.attachments.service import RUNNING, source_conversation
from workbench.attachments.store import (
    CONVERTED_DOCX_MIME,
    IMAGE_ASSET_MIMES,
    MAX_IMAGE_BYTES,
    MAX_REPRESENTATION_BYTES,
    MAX_UPLOAD_BYTES,
    BlobStore,
)
from workbench.attachments.validation import validate_document
from workbench.common import fingerprint, now
from workbench.config import PROJECT_ROOT
from workbench.errors import Conflict, DomainError, LeaseLost, NotFound
from workbench.issues.service import lock_graph


def safe_parser_message(document):
    """Project only fixed public guidance, never exception text or source paths."""
    if not isinstance(document, dict) or document.get("status") not in {"failed", "unavailable"}:
        return None
    error = document.get("error")
    if not isinstance(error, dict):
        return None
    messages = {
        "legacy_doc_converter_unavailable": "旧DOC转换需要本机受限LibreOffice容器及固定镜像；当前不可用，未调用宿主Office。",
        "legacy_doc_image_unpinned": "DOC转换镜像必须固定SHA256，不能在运行时拉取。",
        "legacy_doc_container": "DOC转换容器标识无效。",
        "legacy_doc_mount": "转换暂存路径不支持逗号。",
        "legacy_doc_conversion_failed": "DOC受限转换失败，请核对本机容器环境及固定镜像；原件保持不变。",
        "legacy_doc_timeout": "DOC受限转换超时，原件仍保留。",
        "legacy_doc_output_limit": "DOC转换结果超过50 MiB。",
        "models_missing": "本地解析模型或支持文件未准备完整，未自动下载模型。",
        "models_manifest": "本地解析模型清单无效。",
        "model_integrity": "本地解析模型或支持文件哈希不匹配。",
        "model_unpinned": "本地解析模型没有固定哈希。",
        "format_unsupported": "此格式尚无已启用的解析器，原件仍可保留和下载。",
    }
    code = error.get("code")
    if code == "dependency_unavailable":
        for package in (
            "Pillow",
            "rapidocr",
            "numpy",
            "pypdfium2",
            "docling-slim",
            "docling-core",
            "python-docx",
            "openpyxl",
            "python-pptx",
        ):
            message = f"解析依赖 {package} 未安装或无法加载。"
            if error.get("message") == message:
                return message[:240]
        return "本机解析依赖未安装或无法加载，请核对隔离解析环境。"
    return messages.get(code) if isinstance(code, str) else None


@dataclass(frozen=True)
class ParseLease:
    job_id: str
    owner: str
    token: int
    version_id: str
    filename: str
    storage_key: str
    sha256: str
    options: dict


def act(session, identity, data):
    lock_graph(session)
    job = session.get(AttachmentJob, identity)
    if job is None:
        raise NotFound("附件解析作业")
    version = session.get(AttachmentVersion, job.version_id)
    attachment = session.get(Attachment, version.attachment_id)
    source_conversation(session, attachment.conversation_id, writable=True)
    if attachment.state in {"deleting", "deleted"}:
        raise NotFound("附件（已删除）")
    if job.revision != data.expected_revision:
        raise Conflict("解析作业状态已变化，请刷新后重试")
    if data.action == "retry":
        if job.status in RUNNING:
            raise Conflict("请先等待或取消正在处理的解析作业")
        if data.options is not None:
            job.options = data.options.model_dump(exclude_none=True)
            job.options_hash = fingerprint(job.options)
        job.status, job.error_code, job.error_message = "queued", None, None
        job.lease_owner, job.lease_expires_at, job.finished_at = None, None, None
    else:
        if job.status == "queued":
            job.status, job.finished_at = "cancelled", now()
        elif job.status == "running":
            job.status = "cancel_requested"
        elif job.status not in {"cancel_requested", "cancelled"}:
            raise Conflict("已结束的解析作业不能取消")
    job.revision += 1
    session.flush()
    return job


class AttachmentJobRunner:
    def __init__(self, database, settings):
        self.database, self.settings = database, settings
        self.owner = "attachment-worker-" + str(uuid4())
        self.store = BlobStore(settings.resolved_attachment_dir())
        self.tasks: set[asyncio.Task] = set()
        self._last_collection = 0.0

    def claim(self):
        with self.database.transaction() as session:
            candidate = session.scalar(
                select(AttachmentJob)
                .where(
                    or_(
                        AttachmentJob.status == "queued",
                        AttachmentJob.status.in_(("running", "cancel_requested"))
                        & (AttachmentJob.lease_expires_at < now()),
                    )
                )
                .order_by(AttachmentJob.created_at, AttachmentJob.id)
                .limit(1)
            )
            if candidate is None:
                return None
            version = session.get(AttachmentVersion, candidate.version_id)
            attachment = session.get(Attachment, version.attachment_id)
            if attachment.state in {"deleting", "deleted"}:
                candidate.status, candidate.finished_at = "cancelled", now()
                candidate.revision += 1
                return None
            try:
                source_conversation(session, attachment.conversation_id)
            except DomainError:
                candidate.status, candidate.finished_at = "cancelled", now()
                candidate.revision += 1
                return None
            token = candidate.lease_token
            claimed = session.execute(
                update(AttachmentJob)
                .where(
                    AttachmentJob.id == candidate.id,
                    AttachmentJob.lease_token == token,
                    AttachmentJob.revision == candidate.revision,
                    or_(AttachmentJob.status == "queued", AttachmentJob.lease_expires_at < now()),
                )
                .values(
                    lease_owner=self.owner,
                    lease_token=token + 1,
                    lease_expires_at=now() + self.settings.lease_seconds,
                    status="running" if candidate.status == "queued" else candidate.status,
                    attempt=candidate.attempt + 1,
                    revision=candidate.revision + 1,
                    started_at=now(),
                    cleanup_until=now() + self.settings.attachment_timeout_seconds + 130,
                )
            )
            if claimed.rowcount != 1:
                return None
            return ParseLease(
                candidate.id,
                self.owner,
                token + 1,
                version.id,
                version.filename,
                version.storage_key,
                version.sha256,
                dict(candidate.options),
            )

    def observe(self, lease):
        with self.database.transaction() as session:
            guarded = session.execute(
                update(AttachmentJob)
                .where(
                    AttachmentJob.id == lease.job_id,
                    AttachmentJob.lease_owner == lease.owner,
                    AttachmentJob.lease_token == lease.token,
                    AttachmentJob.status.in_(("running", "cancel_requested")),
                )
                .values(lease_expires_at=now() + self.settings.lease_seconds)
            )
            if guarded.rowcount != 1:
                raise LeaseLost()
            job = session.get(AttachmentJob, lease.job_id, populate_existing=True)
            version = session.get(AttachmentVersion, job.version_id)
            attachment = session.get(Attachment, version.attachment_id)
            source_conversation(session, attachment.conversation_id)
            return "cancel_requested" if attachment.state in {"deleting", "deleted"} else job.status

    def finish(self, lease, *, status, document=None, code=None, output=None, process_limits=None):
        with guard(self.store.root), self.database.transaction() as session:
            guarded = session.execute(
                update(AttachmentJob)
                .where(
                    AttachmentJob.id == lease.job_id,
                    AttachmentJob.lease_owner == lease.owner,
                    AttachmentJob.lease_token == lease.token,
                    AttachmentJob.status.in_(("running", "cancel_requested")),
                )
                .values(lease_expires_at=now() + self.settings.lease_seconds)
            )
            if guarded.rowcount != 1:
                raise LeaseLost()
            job = session.get(AttachmentJob, lease.job_id, populate_existing=True)
            version = session.get(AttachmentVersion, job.version_id)
            attachment = session.get(Attachment, version.attachment_id)
            try:
                source_conversation(session, attachment.conversation_id)
            except DomainError:
                status, document, code = "cancelled", None, "source_unavailable"
            if job.status == "cancel_requested" or attachment.state in {"deleting", "deleted"}:
                status, document, code = "cancelled", None, None
            if output is not None and status != "cancelled":
                document = self._collect(output)
                document["process_limits"] = process_limits
                failed = document["status"] in {"failed", "unavailable"}
                status = "failed" if failed else "succeeded"
                code = "attachment_" + document["status"] if failed else None
            if document is not None:
                document = {**document, "original_sha256": version.sha256}
                sha256, key = self.store.write_bytes(
                    json.dumps(
                        document, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                    ).encode("utf-8")
                )
                representation = AttachmentRepresentation(
                    version_id=version.id,
                    job_id=job.id,
                    sha256=sha256,
                    storage_key=key,
                    status=document["status"],
                    page_count=document.get("page_count"),
                    parser=document.get("parser", {}),
                    coverage=document.get("coverage", {}),
                    warnings=document.get("warnings", []),
                )
                session.add(representation)
                session.flush()
                version.current_representation_id = representation.id
                job.representation_id = representation.id
            job.status, job.finished_at = status, now()
            job.lease_owner, job.lease_expires_at = None, None
            job.revision += 1
            job.error_code = code
            job.error_message = None
            if code:
                job.error_message = safe_parser_message(document) or (
                    "解析未完成，请查看解析状态并选择重试或其他读取方式"
                )

    def _collect(self, output):
        if not output.is_file() or output.stat().st_size > MAX_REPRESENTATION_BYTES:
            raise DomainError("attachment_parser_output", "解析结果缺失或超过资源上限")
        try:
            document = json.loads(output.read_text(encoding="utf-8"))
        except (ValueError, UnicodeError):
            raise DomainError("attachment_parser_output", "解析结果结构无效") from None
        if (
            not isinstance(document, dict)
            or document.get("schema_version") != 1
            or document.get("status")
            not in {"ready", "partial", "needs_selection", "unavailable", "failed"}
        ):
            raise DomainError("attachment_parser_output", "解析结果契约无效")
        validate_document(document)
        segments, assets = document.get("segments"), document.get("assets", [])
        if (
            not isinstance(segments, list)
            or len(segments) > 200000
            or not isinstance(assets, list)
            or len(assets) > 2000
        ):
            raise DomainError("attachment_parser_output", "解析节点超过资源上限")
        seen = set()
        for segment in segments:
            if (
                not isinstance(segment, dict)
                or not isinstance(segment.get("id"), str)
                or not segment["id"]
                or segment["id"] in seen
                or not isinstance(segment.get("text"), str)
                or not isinstance(segment.get("locator"), dict)
            ):
                raise DomainError("attachment_parser_output", "解析节点结构无效")
            seen.add(segment["id"])
        asset_directory = output.parent / "assets"
        if asset_directory.is_symlink():
            raise DomainError("attachment_parser_output", "解析资源目录不能是符号链接")
        asset_root, collected, total = asset_directory.resolve(), [], 0
        payloads = []
        for asset in assets:
            if not isinstance(asset, dict) or not isinstance(asset.get("path"), str):
                raise DomainError("attachment_parser_output", "解析资源结构无效")
            raw_path = Path(asset["path"])
            source = (output.parent / raw_path).resolve()
            if (
                raw_path.is_absolute()
                or ".." in raw_path.parts
                or not source.is_relative_to(asset_root)
                or not source.is_file()
                or (output.parent / raw_path).is_symlink()
            ):
                raise DomainError("attachment_parser_output", "解析资源超出隔离输出目录")
            size = source.stat().st_size
            total += size
            mime = asset.get("mime", asset.get("media_type", "application/octet-stream"))
            converted = asset.get("kind") == "converted_document" and mime == CONVERTED_DOCX_MIME
            if not converted and (
                not isinstance(mime, str)
                or mime not in IMAGE_ASSET_MIMES
                or asset.get("kind") == "converted_document"
            ):
                raise DomainError("attachment_parser_output", "解析资源类型未获允许")
            limit = MAX_UPLOAD_BYTES if converted else MAX_IMAGE_BYTES
            if size > limit or total > 128 * 1024 * 1024:
                raise DomainError("attachment_parser_output", "解析资源超过大小上限")
            payload = source.read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            if asset.get("sha256") != digest:
                raise DomainError("attachment_parser_output", "解析资源哈希不匹配")
            identity = asset.get("asset_id", asset.get("id"))
            if not isinstance(identity, str) or not re.fullmatch(
                r"[A-Za-z0-9_.-]{1,100}", identity
            ):
                raise DomainError("attachment_parser_output", "解析资源标识无效")
            sha256, key = digest, digest + ".blob"
            payloads.append(payload)
            collected.append(
                {k: v for k, v in asset.items() if k != "path"}
                | {
                    "asset_id": identity,
                    "id": identity,
                    "storage_key": key,
                    "sha256": sha256,
                    "mime": mime,
                    "size": size,
                }
            )
        result = {**document, "assets": collected}
        if (
            len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
            > MAX_REPRESENTATION_BYTES - 4096
        ):
            raise DomainError("attachment_parser_output", "解析结果超过表示大小上限")
        # Validate every asset before publishing any bytes to shared storage.
        for payload in payloads:
            self.store.write_bytes(payload)
        return result

    async def _execute(self, lease):
        process = None
        docker_cli = None
        container_name = (
            "mac-doc-" + lease.job_id + "-" + str(lease.token)
            if (self.settings.attachment_doc_image or self.settings.attachment_office_image)
            and (lease.filename.lower().endswith(".doc") or lease.options.get("office_preview"))
            else None
        )
        try:
            if self.observe(lease) == "cancel_requested":
                self.finish(lease, status="cancelled")
                return
            original = self.store.verified_path(lease.storage_key, lease.sha256)
            options = ParseOptions.model_validate(lease.options).model_dump(exclude_none=True)
            with tempfile.TemporaryDirectory(prefix="parse-", dir=self.store.root) as temporary:
                output = Path(temporary) / "result.json"
                environment = {
                    key: value
                    for key, value in os.environ.items()
                    if key.upper()
                    in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "COMSPEC", "PATHEXT"}
                }
                environment.update(
                    PYTHONUTF8="1",
                    PYTHONDONTWRITEBYTECODE="1",
                    PYTHONPATH=str(PROJECT_ROOT / "backend"),
                    OTEL_SDK_DISABLED="true",
                    HF_HUB_OFFLINE="1",
                    TRANSFORMERS_OFFLINE="1",
                )
                if self.settings.attachment_model_dir:
                    environment["MAC_ATTACHMENT_MODEL_DIR"] = str(
                        self.settings.attachment_model_dir
                    )
                if container_name:
                    docker_cli = resolve_docker_cli(self.settings.attachment_docker_cli)
                    environment["MAC_ATTACHMENT_DOC_IMAGE"] = (
                        self.settings.attachment_doc_image or ""
                    )
                    environment["MAC_ATTACHMENT_OFFICE_IMAGE"] = (
                        self.settings.attachment_office_image or ""
                    )
                    environment["MAC_ATTACHMENT_DOC_CONTAINER_NAME"] = container_name
                    environment["MAC_ATTACHMENT_DOCKER_CLI"] = docker_cli or ""
                limits = create_process_limits()
                waiter = None
                try:
                    process = await asyncio.create_subprocess_exec(
                        str(self.settings.attachment_parser_python or sys.executable),
                        "-X",
                        "utf8",
                        "-m",
                        "workbench.attachments.parser_cli",
                        "--input",
                        str(original),
                        "--filename",
                        lease.filename,
                        "--output",
                        str(output),
                        "--options-json",
                        json.dumps(options),
                        cwd=temporary,
                        env=environment,
                        stdin=asyncio.subprocess.DEVNULL,
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                        **parser_spawn_options(),
                    )
                    # The suspended Windows venv launcher has not spawned its
                    # Python descendant yet. Assignment failure must stop it.
                    limits.attach(process.pid)
                    limits.resume(process.pid)
                    began = time.monotonic()
                    waiter = asyncio.create_task(process.wait())
                    while not waiter.done():
                        done, _ = await asyncio.wait(
                            {waiter}, timeout=min(1, self.settings.lease_seconds / 3)
                        )
                        if done:
                            break
                        if self.observe(lease) == "cancel_requested":
                            self.finish(lease, status="cancelled")
                            return
                        if time.monotonic() - began > self.settings.attachment_timeout_seconds:
                            raise DomainError("attachment_timeout", "解析超过时间上限")
                    code = await waiter
                    if code not in (0, 2):
                        raise DomainError("attachment_parser_failed", "解析进程未正常结束")
                    process_limits = limits.describe()
                    # Closing the Job also stops descendants left behind by a
                    # finished launcher, before a successful result is published.
                    limits.close()
                    self.finish(
                        lease,
                        status="succeeded",
                        output=output,
                        process_limits=process_limits,
                    )
                finally:
                    try:
                        limits.close()
                    finally:
                        if process:
                            await self._stop_child(process)
                        if container_name:
                            await self._cleanup_doc(container_name, docker_cli)
                        if waiter:
                            await waiter
        except LeaseLost:
            return
        except asyncio.CancelledError:
            if process:
                await self._stop_child(process)
            # Leave a recoverable expired lease, never publish after shutdown.
            raise
        except Exception as exc:
            try:
                self.finish(
                    lease,
                    status="failed",
                    code=exc.code if isinstance(exc, DomainError) else "attachment_parser_failed",
                )
            except LeaseLost:
                pass
        finally:
            if container_name:
                await self._cleanup_doc(container_name, docker_cli)
            self.release_cleanup(lease)

    def release_cleanup(self, lease):
        with self.database.transaction() as session:
            session.execute(
                update(AttachmentJob)
                .where(AttachmentJob.id == lease.job_id, AttachmentJob.lease_token == lease.token)
                .values(cleanup_until=None)
            )

    async def _cleanup_doc(self, name, docker_cli):
        if not docker_cli or not re.fullmatch(r"mac-doc-[0-9a-f-]{36}-[0-9]+", name):
            return
        process = None
        try:
            kwargs = {"creationflags": 0x08000000} if os.name == "nt" else {}
            with tempfile.TemporaryDirectory(
                prefix="docker-cleanup-", dir=self.store.root
            ) as config:
                process = await asyncio.create_subprocess_exec(
                    docker_cli,
                    "--host",
                    local_daemon(),
                    "--config",
                    config,
                    "rm",
                    "--force",
                    name,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                    env={
                        key: value
                        for key, value in os.environ.items()
                        if key.upper()
                        in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "COMSPEC", "PATHEXT"}
                    },
                    **kwargs,
                )
                await asyncio.wait_for(process.wait(), timeout=5)
        except (OSError, TimeoutError):
            if process and process.returncode is None:
                process.kill()
                await process.wait()

    async def _stop_child(self, process):
        if process.returncode is None:
            if os.name == "nt":
                # A Windows venv launcher owns a second Python process. Kill its
                # newly-created process tree, never a remembered service PID.
                killer = await asyncio.create_subprocess_exec(
                    "taskkill.exe",
                    "/PID",
                    str(process.pid),
                    "/T",
                    "/F",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                    creationflags=0x08000000,
                )
                try:
                    await asyncio.wait_for(killer.wait(), timeout=5)
                except TimeoutError:
                    killer.kill()
                    await killer.wait()
            else:
                import signal

                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
        await process.wait()

    async def tick(self):
        finished = {task for task in self.tasks if task.done()}
        for task in finished:
            if not task.cancelled():
                task.exception()
        self.tasks -= finished
        if time.monotonic() - self._last_collection >= 1:
            from .lifecycle import collect

            self._last_collection = time.monotonic()
            with self.database.transaction() as session:
                pending = session.scalar(
                    select(Attachment.id).where(Attachment.state == "deleting").limit(1)
                )
            if pending:
                with guard(self.store.root), self.database.transaction() as session:
                    collect(session, self.store)
        while len(self.tasks) < self.settings.attachment_concurrency:
            lease = self.claim()
            if lease is None:
                break
            self.tasks.add(asyncio.create_task(self._execute(lease)))

    async def close(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
