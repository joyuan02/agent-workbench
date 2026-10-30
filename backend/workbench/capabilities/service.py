from workbench.capabilities.models import CapabilitySetting
from workbench.capabilities.registry import capabilities
from workbench.common import fingerprint, now
from workbench.errors import Conflict, DomainError


def enabled(session, identity):
    setting = session.get(CapabilitySetting, identity)
    return setting is None or setting.enabled


def describe(session, provider):
    setting = session.get(CapabilitySetting, provider.id)
    return {
        **provider.describe(),
        "enabled": setting.enabled if setting else True,
        "revision": setting.revision if setting else 0,
        "available": True,
        "implementations": [
            {"version": p.version, "provider_id": p.implementation_id or p.id}
            for p in capabilities.versions(provider.id)
        ],
    }


def list_capabilities(session):
    result = []
    for provider in capabilities.values():
        try:
            result.append(describe(session, configured_provider(session, provider.id)))
        except DomainError as exc:
            setting = session.get(CapabilitySetting, provider.id)
            result.append(
                {
                    **describe(session, provider),
                    "version": setting.provider_version,
                    "enabled": False,
                    "available": False,
                    "unavailable_reason": exc.message,
                }
            )
    return result


def configured_provider(session, identity):
    setting = session.get(CapabilitySetting, identity)
    return capabilities.get(identity, setting.provider_version if setting else None)


def set_enabled(session, identity, value, revision, provider_version=None):
    from workbench.issues.service import lock_graph
    from workbench.permissions.policy import write_audit

    lock_graph(session)
    setting = session.get(CapabilitySetting, identity)
    provider = capabilities.get(
        identity, provider_version or (setting.provider_version if setting else None)
    )
    if (setting.revision if setting else 0) != revision:
        raise Conflict("功能设置已变化，请刷新后重试")
    if setting is None:
        setting = CapabilitySetting(id=identity, enabled=value, provider_version=provider.version)
        session.add(setting)
    else:
        setting.enabled, setting.revision, setting.updated_at = value, revision + 1, now()
        setting.provider_version = provider.version
    session.flush()
    write_audit(
        session,
        "capabilities.configure",
        "用户更新功能开关",
        {"capability_id": identity, "enabled": value, "revision": setting.revision},
    )
    return describe(session, provider)


def check_ids(identities):
    for identity in identities:
        capabilities.get(identity)


def freeze_capabilities(session, identities, authorization, profile=None):
    from workbench.capabilities.authorization import CAPABILITY_AUTHORITY

    if authorization.get("authority") != CAPABILITY_AUTHORITY:
        raise DomainError("capability_forbidden", "功能权限必须来自智能体配置", 403)
    snapshots = []
    allowed = set(authorization.get("capability_ids", []))
    for identity in dict.fromkeys(identities):
        provider = configured_provider(session, identity)
        if identity not in allowed:
            raise DomainError(
                "capability_forbidden",
                f"智能体尚未启用“{provider.name}”，请在智能体页面设置功能",
                403,
            )
        if not enabled(session, identity):
            raise DomainError("capability_disabled", f"功能“{provider.name}”已停用", 409)
        for feature in provider.requires:
            if (profile or {}).get(feature) is False:
                raise DomainError(
                    "runtime_incompatible", f"所选运行时不支持“{provider.name}”所需的 {feature}"
                )
        snapshot = describe(session, provider)
        snapshot["definition_hash"] = fingerprint(provider.describe())
        snapshots.append(snapshot)
    return snapshots


def selected_snapshot(run, step, record):
    definition = next((s for s in run.manifest.get("steps", []) if s["key"] == step.key), {})
    return definition.get("actor_snapshot") or record.snapshot


def live_check(session, actor, snapshot):
    from workbench.capabilities.authorization import authorize_capability

    provider = capabilities.get(snapshot["id"], snapshot["version"])
    description = provider.describe()
    # v0.11 snapshots predate optional resource metadata; their contract stays usable.
    if "resource_kind" not in snapshot:
        description.pop("resource_kind", None)
    if "reconcilable" not in snapshot:
        description.pop("reconcilable", None)
    if fingerprint(description) != snapshot["definition_hash"]:
        raise Conflict("功能实现与冻结版本不匹配，请创建新执行")
    if not enabled(session, provider.id):
        raise DomainError("capability_disabled", "该功能已停用", 403)
    authorize_capability(session, actor, provider.id)
    return provider
