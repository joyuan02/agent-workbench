from functools import lru_cache
from os import environ
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ATTACHMENT_IMAGE_DIGEST_PATTERN = r"^(?:[A-Za-z0-9._:/-]+@sha256:|sha256:)[0-9a-f]{64}$"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="WORKBENCH_", env_file=PROJECT_ROOT / ".env", extra="ignore"
    )

    database_url: str = "sqlite:///./data/workbench.db"
    extension_modules: list[str] = Field(default_factory=list, max_length=30)
    artifact_dir: Path = PROJECT_ROOT / "data" / "artifacts"
    model_base_url: str = "https://api.openai.com/v1"
    model_api_key: SecretStr = SecretStr("")
    model_name: str = ""
    model_timeout_seconds: int = Field(default=90, ge=1, le=600)
    worker_concurrency: int = Field(default=4, ge=1, le=16)
    lease_seconds: int = Field(default=45, ge=10, le=600)
    attachment_concurrency: int = Field(default=1, ge=1, le=4)
    attachment_timeout_seconds: int = Field(default=180, ge=5, le=1800)
    attachment_parser_python: Path | None = None
    attachment_model_dir: Path | None = None
    attachment_docker_cli: Path | None = None
    attachment_doc_image: str | None = Field(
        default=None,
        pattern=ATTACHMENT_IMAGE_DIGEST_PATTERN,
    )
    attachment_office_image: str | None = Field(
        default=None,
        pattern=ATTACHMENT_IMAGE_DIGEST_PATTERN,
    )
    api_token: SecretStr = SecretStr("")
    desktop_port: int | None = Field(default=None, ge=1, le=65535)
    desktop_bridge_token: SecretStr = SecretStr("")
    credential_key: SecretStr = SecretStr("")
    credential_key_file: Path = PROJECT_ROOT / "data" / "secrets" / "channel.key"

    def resolved_database_url(self) -> str:
        url = make_url(self.database_url)
        if url.drivername.startswith("sqlite") and url.database not in (None, "", ":memory:"):
            path = Path(url.database)
            if not path.is_absolute():
                path = PROJECT_ROOT / path
            path.parent.mkdir(parents=True, exist_ok=True)
            url = url.set(database=str(path.resolve()))
        return url.render_as_string(hide_password=False)

    def resolved_artifact_dir(self) -> Path:
        return (
            self.artifact_dir
            if self.artifact_dir.is_absolute()
            else PROJECT_ROOT / self.artifact_dir
        )

    def resolved_attachment_dir(self) -> Path:
        return self.resolved_artifact_dir() / "attachments"

    @property
    def live_ready(self) -> bool:
        return bool(self.model_api_key.get_secret_value() and self.model_name)


@lru_cache
def get_settings() -> Settings:
    if "WORKBENCH_DESKTOP_PORT" in environ:
        return Settings(_env_file=None)
    return Settings()
