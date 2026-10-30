"""Load only administrator-configured Python modules in API and Worker alike."""

from importlib import import_module
from threading import RLock

_loaded: set[str] = set()
_lock = RLock()


def install_extensions(settings):
    with _lock:
        if "workbench:builtins" not in _loaded:
            import_module("workbench.runtime.providers")
            from workbench.capabilities.builtins import install

            install()
            _loaded.add("workbench:builtins")
        for module_name in settings.extension_modules:
            if module_name in _loaded:
                continue
            module = import_module(module_name)
            module.register()
            _loaded.add(module_name)
