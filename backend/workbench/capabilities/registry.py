from workbench.framework.contracts import CapabilityProvider
from workbench.framework.registry import Registry

capabilities: Registry[CapabilityProvider] = Registry("功能实现")


def register(provider: CapabilityProvider):
    if (
        not provider.id
        or len(provider.id) > 50
        or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789._" for c in provider.id)
    ):
        raise ValueError("Capability IDs use lowercase letters, numbers, dots and underscores")
    if any(
        p.tool_name == provider.tool_name and p.id != provider.id for p in capabilities.values()
    ):
        raise ValueError("Capability tool name collision")
    capabilities.register(provider.id, provider.version, provider)
