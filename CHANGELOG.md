# 更新日志 · Changelog

[简体中文 README](README.md) · [English README](README.en.md)

这里按 GitHub 仓库记录列出版本变更。使用入口与操作说明见各功能文档。

This file records version changes in the GitHub repository. Feature documentation covers setup and usage.

## v0.19.0 · 2026-12-05

- **独立复核 / Independent review.** 可为正式成果固定复核智能体版本和资料范围，复核记录可追溯并引用回原任务。Pin the reviewer and selected sources, then trace or cite the review in the original task.
- **变更复审 / Change review.** 从已验收运行预览依赖影响，对比两轮冻结来源、成果及人工决定。Preview dependency impacts from an accepted run and compare the two runs’ sources, deliverables and decisions.
- **成果沿用与用量 / Result reuse and usage.** 可选择沿用满足条件的中间成果，人工仍需确认本轮结果。用量按本轮实际执行记录汇总。Opt in to carrying forward eligible intermediate results while keeping acceptance fresh and reporting usage from the current run.

## v0.18.1 · 2026-12-04

- **界面 / Interface.** 使用 Tailwind CSS 统一主题间距、卡片、排版和按钮反馈。浅色与深色主题采用中性色，关键操作使用低饱和紫灰色。Unified spacing, cards, typography, and interaction feedback with Tailwind CSS. Both themes use neutral surfaces and one muted accent for primary actions.

## v0.18.0 · 2026-12-04

- **Windows 桌面版 / Windows desktop app.** 安装包内置本地执行环境。支持首次启动新建工作区或复制旧版资料，以及在关闭窗口时选择保留后台执行。The installer includes the local runtime, with first-launch workspace import and an option to keep work running in the system tray. [桌面版指南](docs/desktop.md)
- **本地文件 / Local files.** 桌面版可按项目授权文件夹，将明确选中的文件导入任务并保留附件版本。Grant folder access by project and import selected files into tasks as versioned attachments.
- **工作区界面 / Workspace interface.** 简化项目导航与任务列表，压缩任务卡片，手机宽度下可横向切换看板阶段。Project navigation, task rows and cards use a more compact layout. At phone widths, the board scrolls horizontally across stages.

## v0.17.0 · 2026-11-14

- **项目工作流 / Project workflows.** 从模板、空白或父子任务建流程，支持角色绑定、并行交接、人工输入和成果验收。Build workflows from templates, a blank definition or task hierarchies, with agent assignments, parallel handoffs, human input and acceptance. [项目工作流说明（v0.16.0 实现记录）](docs/releases/v0.16.0.md)
- **QQ 接入 / QQ integration.** 总机器人可启动和查询已授权工作流，专属机器人可对应自建智能体，绑定群可接收人工审核的摘要。A coordinator can start and check approved workflows, dedicated bots can represent user-created agents, and paired groups can receive reviewed summaries. [QQ 版本记录](docs/releases/v0.17.0.md)

## v0.15.0 · 2026-11-05

- **工作检查与经验改进 / Work assurance and scoped learning.** 记录 Skill 选择和交付依据，支持共享参数核算、复核修订与人工采纳经验。Record Skill choices and delivery evidence, check shared calculations, track review and revision, and adopt lessons with human approval. [版本记录](docs/releases/v0.15.0.md)

## v0.14.1 · 2026-11-04

- **GitHub Skill 导入 / GitHub Skill imports.** 改进公开 GitHub 接口限流时的恢复与错误提示。Improve recovery and error messages when GitHub rate-limits public Skill imports. [导入说明](docs/github-skill-import.md)

## v0.14.0 · 2026-11-01

- **Skill 与界面 / Skills and workspace.** Skill 与智能体可从两侧绑定，简化项目与任务看板操作。Manage Skill bindings from either side and streamline project and board interactions. [工作台与双向绑定](docs/STUDIO_BINDINGS_20261101.md)

## v0.13.1 · 2026-11-01

- **Skill 去重 / Skill deduplication.** 改进跨系统重复包识别，提示复用版本或新增版本。Improve cross-platform duplicate detection and explain when an existing version is reused or a new version is created. [去重与版本提示](docs/SKILL_IMPORT_DEDUP_20261101.md)

## v0.13.0 · 2026-10-31

- **仓库初始版本 / Initial repository version.** 包含项目工作区、父子任务导航、私聊中断和统一场景实验。Includes projects, parent and child task navigation, private chat cancellation and unified scenario experiments. [工作区与场景实验](docs/PROJECT_WORKBENCH_SCENARIOS_20261031.md)
