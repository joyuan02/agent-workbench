"""Guide tools use the same selection, authorization and lifecycle as all capabilities."""

from workbench.resources.invocations import require_services


async def guide(args, context):
    return await require_services(context).platform_guide(args)


async def status(args, context):
    return await require_services(context).task_status(args)


async def navigate(args, context):
    return await require_services(context).platform_navigate(args)


def install():
    from workbench.capabilities.registry import register
    from workbench.framework.contracts import CapabilityProvider
    from workbench.guidance.catalog import GuideArgs
    from workbench.guidance.navigation import NavigateArgs
    from workbench.guidance.status import StatusArgs

    for provider in (
        CapabilityProvider(
            "platform_navigate",
            "1",
            "平台导航卡片",
            "为平台白名单页面、当前步骤或诊断授权任务、当前智能体权限或能力配置生成导航卡片。"
            "不接受URL，不启动任务或修改配置。点击时再次校验当前授权与目标归属。",
            "规划与指南",
            NavigateArgs,
            navigate,
            effect="read",
        ),
        CapabilityProvider(
            "platform_guide",
            "1",
            "平台功能指南",
            "查询通用平台功能说明、能力目录及当前步骤的选择、授权、资源与运行时可用性。"
            "不读取其他任务或密钥，不执行配置变更；可用性检查不代表实际服务探测通过。",
            "规划与指南",
            GuideArgs,
            guide,
            effect="read",
        ),
        CapabilityProvider(
            "task_status",
            "1",
            "任务状态查询",
            "查询当前运行和当前步骤的真实记录状态；提供case_id时复用该诊断授权的summary范围与读取额度。"
            "不读取并行同伴内容，不改变任务阶段，不以规划记录判断完成或验收。",
            "规划与指南",
            StatusArgs,
            status,
            effect="read",
            retry_safe=False,
        ),
    ):
        register(provider)
