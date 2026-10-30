from dataclasses import dataclass, field

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from workbench.channels.credentials import CredentialVault
from workbench.channels.models import Channel, ChannelVersion
from workbench.channels.schemas import ChannelCreate, ChannelPublish, ConnectionConfig
from workbench.common import fingerprint, new_id
from workbench.config import Settings
from workbench.errors import Conflict, DomainError, NotFound


@dataclass(frozen=True)
class ChannelConnection:
    config: ConnectionConfig
    api_key: str = field(repr=False)


def get_channel(session: Session, channel_id: str) -> Channel:
    channel = session.get(Channel, channel_id)
    if channel is None:
        raise NotFound("连接通道")
    return channel


def current_version(session: Session, channel: Channel) -> ChannelVersion:
    return session.scalar(
        select(ChannelVersion).where(
            ChannelVersion.channel_id == channel.id,
            ChannelVersion.version == channel.revision,
        )
    )


def describe_channel(session: Session, channel: Channel) -> dict:
    version = current_version(session, channel)
    return {
        "id": channel.id,
        "name": channel.name,
        "revision": channel.revision,
        "version_id": version.id,
        "enabled": channel.enabled,
        "config": version.config,
        "has_credential": bool(version.encrypted_api_key),
        "last_test": version.last_test,
        "created_at": channel.created_at,
    }


def list_channels(session: Session) -> list[dict]:
    return [
        describe_channel(session, item)
        for item in session.scalars(select(Channel).order_by(Channel.created_at))
    ]


def _credential(
    channel_id: str, data: ChannelCreate, settings: Settings, previous: str | None = None
) -> str | None:
    if not data.config.requires_api_key:
        return None
    if data.api_key is not None:
        return CredentialVault(settings).encrypt(channel_id, data.api_key.get_secret_value())
    if previous:
        return previous
    raise DomainError("credential_required", "这个通道需要 API Key")


def create_channel(session: Session, data: ChannelCreate, settings: Settings) -> dict:
    channel = Channel(id=new_id(), name=data.name, enabled=data.enabled)
    encrypted = _credential(channel.id, data, settings)
    session.add(channel)
    session.flush()
    session.add(
        ChannelVersion(
            channel_id=channel.id,
            version=1,
            config=data.config.model_dump(),
            encrypted_api_key=encrypted,
        )
    )
    session.flush()
    return describe_channel(session, channel)


def publish_channel(
    session: Session, channel_id: str, data: ChannelPublish, settings: Settings
) -> dict:
    channel = get_channel(session, channel_id)
    if channel.revision != data.expected_revision:
        raise Conflict("通道已被修改，请刷新后重试")
    previous = current_version(session, channel)
    encrypted = _credential(channel.id, data, settings, previous.encrypted_api_key)
    if (
        data.api_key is None
        and encrypted is not None
        and data.config.base_url != previous.config["base_url"]
    ):
        raise DomainError(
            "credential_reentry_required", "修改 API 地址时请重新填写 API Key，确认凭据发送目标"
        )
    changed = session.execute(
        update(Channel)
        .where(
            Channel.id == channel.id,
            Channel.revision == data.expected_revision,
        )
        .values(name=data.name, enabled=data.enabled, revision=data.expected_revision + 1)
    )
    if changed.rowcount != 1:
        raise Conflict("通道已被修改，请刷新后重试")
    session.add(
        ChannelVersion(
            channel_id=channel.id,
            version=data.expected_revision + 1,
            config=data.config.model_dump(),
            encrypted_api_key=encrypted,
        )
    )
    session.flush()
    session.refresh(channel)
    return describe_channel(session, channel)


def snapshot_channel(session: Session, channel_id: str) -> dict:
    channel = get_channel(session, channel_id)
    if not channel.enabled:
        raise DomainError("channel_disabled", "所选连接通道已停用", 409)
    version = current_version(session, channel)
    if version.config["requires_api_key"] and not version.encrypted_api_key:
        raise DomainError("credential_required", "所选连接通道缺少凭据")
    return {
        "id": channel.id,
        "name": channel.name,
        "version_id": version.id,
        "revision": version.version,
        "config": version.config,
        "config_hash": fingerprint(version.config),
        "effective_config": ConnectionConfig.model_validate(version.config).model_dump(),
        "effective_config_hash": fingerprint(
            ConnectionConfig.model_validate(version.config).model_dump()
        ),
        "snapshot_version": 2,
    }


def resolve_connection(session: Session, snapshot: dict, settings: Settings) -> ChannelConnection:
    channel = get_channel(session, snapshot["id"])
    if not channel.enabled:
        raise DomainError("channel_disabled", "连接通道已停用，任务未继续调用", 409)
    version = session.get(ChannelVersion, snapshot["version_id"])
    if (
        version is None
        or version.channel_id != channel.id
        or fingerprint(version.config) != snapshot["config_hash"]
    ):
        raise DomainError("channel_snapshot_invalid", "通道版本与执行快照不匹配", 409)
    if snapshot.get("effective_config") and fingerprint(
        snapshot["effective_config"]
    ) != snapshot.get("effective_config_hash"):
        raise DomainError("channel_snapshot_invalid", "已解析通道参数快照校验失败", 409)
    from workbench.channels.legacy import legacy_config

    raw = snapshot.get("effective_config") or legacy_config(version.config)
    config = ConnectionConfig.model_validate(raw)
    key = (
        CredentialVault(settings).decrypt(channel.id, version.encrypted_api_key)
        if version.encrypted_api_key
        else ""
    )
    if config.requires_api_key and not key:
        raise DomainError("credential_required", "通道缺少 API Key")
    return ChannelConnection(config, key)
