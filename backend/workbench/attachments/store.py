"""A binary content-addressed store separate from legacy UTF-8 artifacts."""

import hashlib
import os
import re
import tempfile
from pathlib import Path

from workbench.errors import DomainError, NotFound

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_REPRESENTATION_BYTES = 64 * 1024 * 1024
CONVERTED_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
IMAGE_ASSET_MIMES = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp", "image/tiff"}
)
_KEY = re.compile(r"^[0-9a-f]{64}\.blob$")


class BlobStore:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    @classmethod
    def from_artifacts(cls, root: Path):
        return cls(Path(root) / "attachments")

    def _path(self, key):
        if not isinstance(key, str) or not _KEY.fullmatch(key):
            raise DomainError("attachment_integrity", "附件存储标识无效", 409)
        path = (self.root / key).resolve()
        if path.parent != self.root:
            raise DomainError("attachment_integrity", "附件存储范围无效", 409)
        return path

    def verified_path(self, key, sha256, *, max_bytes=MAX_REPRESENTATION_BYTES):
        path = self._path(key)
        if not path.is_file():
            raise NotFound("附件原件或派生文件")
        if path.stat().st_size > max_bytes:
            raise DomainError("attachment_size", "附件超过读取资源上限", 413)
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(256 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != sha256 or key != sha256 + ".blob":
            raise DomainError("attachment_integrity", "附件内容哈希校验失败", 409)
        return path

    def read_bytes(self, storage_key, sha256, *, max_bytes=MAX_UPLOAD_BYTES):
        return self.verified_path(storage_key, sha256, max_bytes=max_bytes).read_bytes()

    def commit_file(self, path: Path, sha256: str, size: int):
        if size <= 0 or size > MAX_REPRESENTATION_BYTES:
            raise DomainError("attachment_size", "附件为空或超过资源上限", 413)
        key = sha256 + ".blob"
        destination = self._path(key)
        if destination.exists():
            self.verified_path(key, sha256)
        else:
            os.replace(path, destination)
        return sha256, key

    def write_bytes(self, data: bytes):
        self.root.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(data).hexdigest()
        descriptor, name = tempfile.mkstemp(prefix="pending-", dir=self.root)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as target:
                target.write(data)
                target.flush()
                os.fsync(target.fileno())
            return self.commit_file(temporary, digest, len(data))
        finally:
            temporary.unlink(missing_ok=True)

    async def ingest(self, upload, *, max_bytes=MAX_UPLOAD_BYTES):
        self.root.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(prefix="upload-", dir=self.root)
        temporary = Path(name)
        digest, size = hashlib.sha256(), 0
        try:
            with os.fdopen(descriptor, "wb") as target:
                while chunk := await upload.read(256 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        raise DomainError("attachment_size", "附件超过上传大小上限", 413)
                    target.write(chunk)
                    digest.update(chunk)
                target.flush()
                os.fsync(target.fileno())
            sha256, key = self.commit_file(temporary, digest.hexdigest(), size)
            return {"sha256": sha256, "storage_key": key, "size": size}
        finally:
            temporary.unlink(missing_ok=True)
