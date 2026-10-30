"""Resolve all defaults once, at authorization, for every execution entry point."""


def freeze_runtime(model, channel, settings):
    import workbench.runtime.providers  # noqa: F401 -- install built-in drivers
    from workbench.framework.drivers import drivers

    driver = drivers.get(model["provider"], model.get("driver_version"))
    driver.options.model_validate(model.get("driver_options", {}))
    model["driver_version"] = driver.version
    frozen = driver.freeze(model, channel, settings)
    return {**frozen, "runtime_driver": driver.describe()}
