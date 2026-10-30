"""Read-only execution checks. Never decrypt credentials for a preview."""

from workbench.catalog.service import latest_version
from workbench.channels.models import Channel
from workbench.channels.service import current_version
from workbench.conversations.models import ConversationMember, TaskCycle
from workbench.conversations.routing import candidates


def warnings_for(session, item, plan):
    warnings = []
    members = {m["id"]: m for m in candidates(session, item)}
    for mid in dict.fromkeys(s["member_id"] for s in plan["steps"]):
        member = members.get(mid)
        if not member:
            warnings.append({"code": "member_unavailable", "message": "计划中的成员已移除"})
            continue
        from workbench.capabilities.authorization import freeze_authority
        from workbench.capabilities.service import freeze_capabilities
        from workbench.errors import DomainError
        from workbench.framework.resolution import resolve

        config, _ = resolve(
            latest_version(session, member["agent_version_id"]).config,
            [
                ("task", item.run_settings.get("execution", {})),
                ("request", plan.get("execution_options", {})),
            ],
        )
        model = config["model"]
        from workbench.framework.drivers import drivers

        try:
            driver = drivers.get(model["provider"], model.get("driver_version"))
        except DomainError as exc:
            warnings.append({"code": exc.code, "message": member["alias"] + "：" + exc.message})
            continue
        try:
            freeze_capabilities(
                session,
                config.get("capability_ids", []),
                freeze_authority(session, member["agent_id"]),
            )
        except DomainError as exc:
            warnings.append({"code": exc.code, "message": member["alias"] + "：" + exc.message})
        if driver.kind != "agent_executor" and model.get("max_output_tokens", 2000) <= 2000:
            warnings.append(
                {
                    "code": "output_limit_low",
                    "message": member["alias"]
                    + " 的输出额度为2000 Token或更低；长正文或思考模式可能截断，可在智能体配置中调整。",
                }
            )
        if driver.kind == "agent_executor":
            if not item.run_settings.get("environment", {}).get("connection_id"):
                warnings.append(
                    {
                        "code": "environment_missing",
                        "message": member["alias"] + " 需要在任务中选择隔离执行环境",
                    }
                )
            if driver.controls.get("output_limit") is not True:
                warnings.append(
                    {
                        "code": "executor_budget_partial",
                        "message": member["alias"]
                        + " 的完整执行器不实施平台Token目标硬上限，内部调用用量可能不完整",
                    }
                )
        local = session.get(ConversationMember, mid) if not mid.startswith("library:") else None
        explicit_channel = plan.get("execution_options", {}).get(
            "channel_id"
        ) or item.run_settings.get("execution", {}).get("channel_id")
        channel_id = explicit_channel or (
            local.channel_id if local and local.channel_id else model.get("channel_id")
        )
        if model["provider"] == "demo" and not channel_id:
            warnings.append(
                {
                    "code": "demo_model",
                    "message": member["alias"] + " 使用演示运行时，仅产生演示内容",
                }
            )
        if channel_id:
            channel = session.get(Channel, channel_id)
            if not channel or not channel.enabled:
                warnings.append(
                    {"code": "channel_disabled", "message": member["alias"] + " 的运行时不可用"}
                )
            else:
                version = current_version(session, channel)
                from workbench.channels.profiles import resolve_profile

                actual_model = (
                    version.config["default_model"]
                    if local and local.channel_id and not explicit_channel
                    else (model.get("model") or version.config["default_model"])
                )
                profile = resolve_profile(version.config, actual_model)
                if (
                    profile.get("context_tokens") is None
                    or profile.get("max_output_tokens") is None
                ):
                    warnings.append(
                        {
                            "code": "model_capability_unknown",
                            "message": member["alias"]
                            + " 的模型容量尚未完整配置，预算将明确标注估算；可在运行时配置模型能力",
                        }
                    )
                if (
                    profile.get("max_output_tokens")
                    and model["max_output_tokens"] > profile["max_output_tokens"]
                ):
                    warnings.append(
                        {
                            "code": "model_output_budget",
                            "message": member["alias"] + " 的输出目标超过该模型上限，开始前需调整",
                        }
                    )
                if version.config.get("requires_api_key") and not version.encrypted_api_key:
                    warnings.append(
                        {
                            "code": "credential_required",
                            "message": member["alias"] + " 的运行时缺少凭据",
                        }
                    )
    cycle = session.get(TaskCycle, item.active_cycle_id) if item.active_cycle_id else None
    pending = len([s for s in plan["steps"] if s.get("status") not in ("succeeded", "skipped")])
    if cycle and cycle.execution_mode != "auto" and cycle.max_calls - cycle.used_calls < pending:
        warnings.append(
            {
                "code": "budget_low",
                "message": "剩余调用额度不足以覆盖全部待执行步骤，工具交互也会消耗额度",
            }
        )
    if "@" in item.description and len(plan["steps"]) == 1 and item.active_task_execution_id:
        warnings.append(
            {
                "code": "separate_request",
                "message": "本次仅安排一个成员；原任务的后续接力仍保留在当前任务安排中",
            }
        )
    return warnings
