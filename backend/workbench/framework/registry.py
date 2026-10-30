"""Explicit versioned registration. Importing a Skill never installs executable code."""

from workbench.errors import DomainError


class Registry[T]:
    def __init__(self, kind: str):
        self.kind = kind
        self._items: dict[tuple[str, str], T] = {}
        self._current: dict[str, str] = {}

    def register(self, identity: str, version: str, value: T) -> None:
        if not identity or len(identity) > 100 or not version or len(version) > 30:
            raise ValueError("Extension identity or version is invalid")
        key = (identity, version)
        if key in self._items:
            raise ValueError(f"Duplicate {self.kind}: {identity}@{version}")
        self._items[key] = value
        self._current[identity] = version

    def get(self, identity: str, version: str | None = None) -> T:
        selected = version if version is not None else self._current.get(identity)
        try:
            return self._items[(identity, selected)]
        except KeyError:
            raise DomainError(
                "extension_unavailable",
                f"{self.kind}不可用：{identity}@{selected or 'unknown'}",
                409,
            ) from None

    def values(self) -> list[T]:
        return [self._items[(key, version)] for key, version in self._current.items()]

    def versions(self, identity: str) -> list[T]:
        return [item for (key, _version), item in self._items.items() if key == identity]
