"""Authenticated encryption; credentials never enter public channel descriptions or run inputs."""

import json
import os
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from workbench.config import PROJECT_ROOT, Settings
from workbench.errors import DomainError


class CredentialVault:
    def __init__(self, settings: Settings):
        self.settings = settings

    def _cipher(self, create: bool = False) -> Fernet:
        configured = self.settings.credential_key.get_secret_value()
        if configured:
            key = configured.encode("ascii", errors="replace")
        else:
            path = self.settings.credential_key_file
            if not path.is_absolute():
                path = PROJECT_ROOT / path
            if create and not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                # Publish a complete key atomically. Concurrent writers must load the winner.
                temporary = path.with_name(path.name + f".{uuid4().hex}.tmp")
                descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    with os.fdopen(descriptor, "wb") as target:
                        target.write(Fernet.generate_key())
                        target.flush()
                        os.fsync(target.fileno())
                    try:
                        os.link(temporary, path)
                    except FileExistsError:
                        pass
                finally:
                    temporary.unlink(missing_ok=True)
            try:
                key = path.read_bytes().strip()
            except OSError as exc:
                raise DomainError(
                    "credential_key_missing", "无法读取通道加密密钥，请检查配置与权限", 409
                ) from exc
        try:
            return Fernet(key)
        except (ValueError, TypeError) as exc:
            raise DomainError("credential_key_invalid", "通道加密密钥格式无效", 409) from exc

    def encrypt(self, channel_id: str, api_key: str) -> str:
        payload = json.dumps({"channel_id": channel_id, "api_key": api_key}).encode()
        return self._cipher(create=True).encrypt(payload).decode("ascii")

    def decrypt(self, channel_id: str, ciphertext: str) -> str:
        try:
            value = json.loads(self._cipher().decrypt(ciphertext.encode("ascii")))
            if value["channel_id"] != channel_id or not isinstance(value["api_key"], str):
                raise ValueError("invalid credential binding")
            return value["api_key"]
        except (InvalidToken, ValueError, KeyError, TypeError) as exc:
            raise DomainError(
                "credential_unavailable",
                "通道凭据无法解密，请恢复原加密密钥或重新保存 API Key",
                409,
            ) from exc
