from pydantic import ValidationError
from sqlalchemy import select

from workbench.channels.credentials import CredentialVault
from workbench.common import new_id
from workbench.errors import Conflict, DomainError, NotFound
from workbench.permissions.policy import write_audit
from workbench.resources.models import ServiceConnection
from workbench.resources.registry import services


def describe(row):
    try:
        provider = services.get(row.provider, row.provider_version)
        availability = {"kind": provider.kind, "available": True}
    except DomainError as exc:
        availability = {"kind": "unknown", "available": False, "unavailable_reason": exc.message}
    return {
        "id": row.id,
        "name": row.name,
        "provider": row.provider,
        "provider_version": row.provider_version,
        **availability,
        "config": row.config,
        "enabled": row.enabled,
        "revision": row.revision,
        "has_credential": bool(row.encrypted_credential),
        "last_test": row.last_test or {},
    }


def get(session, identity, kind=None):
    row = session.get(ServiceConnection, identity) if identity else None
    if not row or (kind and services.get(row.provider, row.provider_version).kind != kind):
        raise NotFound("外部服务连接")
    return row


def list_connections(session):
    return [
        describe(r)
        for r in session.scalars(select(ServiceConnection).order_by(ServiceConnection.created_at))
    ]


def save(session, data, settings, identity=None):
    from workbench.issues.service import lock_graph

    lock_graph(session)
    provider = services.get(data.provider, data.provider_version)
    try:
        config = provider.options.model_validate(data.config).model_dump()
    except ValidationError:
        raise DomainError(
            "service_configuration", "服务配置无效，请检查必填字段、地址和取值范围", 422
        ) from None
    row = get(session, identity) if identity else None
    if row and row.revision != data.expected_revision:
        raise Conflict("连接已变化，请刷新后重试")
    if (
        row
        and row.encrypted_credential
        and (row.provider != data.provider or row.config.get("base_url") != config.get("base_url"))
        and data.api_key is None
    ):
        raise DomainError(
            "credential_destination_changed", "目的服务变化，需明确提供该目的端点的新凭据"
        )
    if not row:
        row = ServiceConnection(id=new_id(), name=data.name, provider=data.provider, config=config)
        session.add(row)
    else:
        row.revision += 1
    row.name, row.provider, row.config, row.enabled = data.name, data.provider, config, data.enabled
    row.provider_version = provider.version
    row.last_test = {}
    if data.api_key is not None:
        key = data.api_key.get_secret_value()
        row.encrypted_credential = (
            CredentialVault(settings).encrypt("service:" + row.id, key) if key else None
        )
    session.flush()
    write_audit(
        session,
        "connections.configure",
        "更新外部服务连接",
        {"id": row.id, "provider": row.provider, "revision": row.revision},
    )
    return describe(row)


def freeze(session, identity, kind):
    row = get(session, identity, kind)
    if not row.enabled:
        raise DomainError("service_disabled", "外部服务连接已停用")
    return {
        "id": row.id,
        "revision": row.revision,
        "provider": row.provider,
        "provider_version": row.provider_version,
        "config_schema_version": row.provider_version,
        "config": row.config,
    }


def resolve(session, snapshot, settings, kind):
    row = get(session, snapshot["id"], kind)
    if not row.enabled or row.revision != snapshot["revision"]:
        raise DomainError("service_changed", "服务连接已变化或停用，请创建新执行")
    services.get(snapshot["provider"], snapshot.get("provider_version", "1"))
    key = (
        CredentialVault(settings).decrypt("service:" + row.id, row.encrypted_credential)
        if row.encrypted_credential
        else ""
    )
    return snapshot["config"], key
