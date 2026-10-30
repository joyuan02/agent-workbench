import hashlib
import os
import tempfile
from pathlib import Path

from sqlalchemy.orm import Session

from workbench.errors import DomainError, NotFound
from workbench.policies import MAX_TEXT_BYTES
from workbench.runtime.models import Artifact


class ArtifactStore:
    """Content-addressed immutable blobs; callers authorize by artifact ID first."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def write(self, content: str) -> tuple[str, str]:
        if not content.strip() or len(content.encode("utf-8")) > MAX_TEXT_BYTES:
            raise DomainError("invalid_output", "输出为空或超过平台 8 MiB 正文上限")
        encoded = content.encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        key = f"{digest}.md"
        destination = self.root / key
        if not destination.exists():
            descriptor, temporary = tempfile.mkstemp(dir=self.root, prefix="pending-")
            try:
                with os.fdopen(descriptor, "wb") as output:
                    output.write(encoded)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, destination)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        return digest, key

    def read(self, artifact: Artifact) -> str:
        path = (self.root / artifact.storage_key).resolve()
        if path.parent != self.root or not path.is_file():
            raise NotFound("成果文件")
        content = path.read_bytes().decode("utf-8")
        if hashlib.sha256(content.encode("utf-8")).hexdigest() != artifact.content_hash:
            raise DomainError("artifact_integrity", "成果内容校验失败", 500)
        return content


def describe_artifact(artifact: Artifact, content: str | None = None) -> dict:
    result = {
        "id": artifact.id,
        "version": artifact.version,
        "is_current": artifact.is_current,
        "supersedes_id": artifact.supersedes_id,
        "issue_run_id": artifact.issue_run_id,
        "title": artifact.title,
        "output_slot": artifact.output_slot,
        "content_hash": artifact.content_hash,
        "input_refs": artifact.input_refs,
        "validation": artifact.validation,
        "created_at": artifact.created_at,
    }
    if content is not None:
        result["content"] = content
    return result


def read_allowed_inputs(
    session: Session, store: ArtifactStore, artifact_ids: list[str], allowed_ids: set[str]
) -> list[dict]:
    if not set(artifact_ids).issubset(allowed_ids):
        raise DomainError("context_forbidden", "该运行无权读取指定成果", 403)
    result = []
    for artifact_id in artifact_ids:
        artifact = session.get(Artifact, artifact_id)
        if artifact is None:
            raise NotFound("输入成果")
        result.append(
            {
                "id": artifact.id,
                "title": artifact.title,
                "version": artifact.version,
                "producer_step_id": artifact.producer_step_id,
                "is_current": artifact.is_current,
                "content_hash": artifact.content_hash,
                "content": store.read(artifact),
            }
        )
    return result
