# MAC · 多智能体协作工作台

[简体中文](README.md) · [English](README.en.md) · [更新日志](CHANGELOG.md)

MAC 是一个本地运行的多智能体协作工作台。你可以用自己创建的智能体组队，为每个角色选择模型、指令、SOP 和 Skill，把复杂任务组织成可重复运行的项目工作流，并在同一个工作区审阅成果和依据。

[体验一个工作流](#体验一个工作流) · [快速开始](#快速开始) · [配置与开发文档](#配置与开发文档)

## MAC 能做什么

| 功能 | 你可以怎么用 |
| --- | --- |
| **自建智能体** | 为研究、举证、复核等不同职责配置各自的模型、指令和 Skill。先在私聊里试用，再把它们加入项目。 |
| **项目与工作流** | 按项目组织任务和资料，拆分父子任务，从模板、空白或现有子任务建立工作流。明确每一步交给谁、何时执行、接收哪份成果。 |
| **资料与成果审阅** | 从 PDF、Word、表格、图片等附件中选定阅读范围。对已交付成果可指定另一位智能体独立复核，并把复核成果引用回原任务。 |
| **场景实验** | 在同一组场景下比较规则策略或让智能体参与，检查动作、执行轨迹和目标是否达成。结论适用于实验设定。 |
| **QQ 接入** | 用总机器人从 QQ 启动和查询已授权的工作流，也可让常用智能体拥有自己的 QQ 机器人身份。 [QQ 接入指南](docs/QQ.md) |

日常问题可以在私聊里解决。一次性的多角色任务可以在任务讨论里用 `@` 提及参与者、预览安排后再运行。需要重复执行、自动交接或人工验收时，可以在项目里建立工作流。

## 体验一个工作流

以「比较两种活动入场方案」为例：

1. 在**工作区**创建项目，写明预计人数、场地和志愿者数量。
2. 打开项目的 **工作流 → 新建工作流**，选择内置的「方案评审」模板。给提案、举证、独立复核三个职责分配自己的智能体，提案与复核由不同智能体负责。
3. 通过运行预检后启动。提案智能体先交付方案，举证与复核并行检查，再由提案智能体综合修订。每一步的产物会交给指定的下游步骤。
4. 在**最终验收**打开报告，回查原提案、证据和异议，选择接受结果或退回修订。需要收集新条件的流程还可以增加人工输入节点。

在**用量与交接**回看实际执行、等待时间和资料版本。条件变化时，从一轮已验收的运行发起**变更复审**，检查影响范围，再对比两轮成果和人工决定。可以选择沿用符合条件的中间成果，每轮仍需单独验收。也可以复用同一模板，绑定另一组智能体。 [项目工作流规格](docs/PROJECT_WORKFLOW_SPEC.md) · [成果审阅与经验改进](docs/work-assurance.md)

## 快速开始

### 安装 Windows 桌面版

Windows x64 安装版内置本地执行环境。首次打开可创建工作区或导入旧版资料，并可按项目授权读取本机文件夹。 [安装、迁移与本地文件](docs/desktop.md)

### 从源码运行

源码安装需要 **Git、Python 3.12+、Node.js 22.12+**。Windows PowerShell 示例：

```powershell
git clone https://github.com/joyuan02/agent-workbench.git
cd agent-workbench
py -3.12 scripts/manage.py setup
.\.venv\Scripts\python.exe -X utf8 scripts/manage.py start
```

macOS/Linux 可用 `python3.12 scripts/manage.py setup`，随后运行 `.venv/bin/python -X utf8 scripts/manage.py start`。打开 [本机工作台](http://127.0.0.1:8000)。Windows 构建后也可双击 `start-workbench.cmd` 启动。

- **先熟悉界面**。在「智能体」里新建一个角色，选择演示模型，再在「私聊」中新建会话试发一条消息。演示模型用于看执行和交付流程。
- **开始真实项目**。在「运行时 → 模型连接」填写模型服务的基础地址、模型 ID 和 API Key，再配置角色。服务调用按提供方规则计费。 [模型连接指南](docs/CHANNELS.md)

基础聊天、任务与工作流可直接运行。Docker 用于可选的 Office 转换等能力。关闭浏览器后后台仍继续运行，可将启动命令的 `start` 换成 `status` 或 `stop` 来查看或停止服务。

## 配置与开发文档

| 内容 | 指南 |
| --- | --- |
| 智能体与 Skill | [平台 Skills](docs/PLATFORM_SKILLS.md) · [Skill 导入](docs/SKILL_INSTALLS.md) · [双向绑定](docs/STUDIO_BINDINGS_20261101.md) |
| 附件与视觉 | [附件格式、阅读范围与引用](docs/ATTACHMENTS.md) · [解析与 OCR 环境](docs/attachment-parser/README.md) · [Office 转换](docs/ATTACHMENT_DOCKER_20261028.md) |
| 联网搜索与工程执行 | [Tavily 搜索](docs/WEB_EXECUTION_RECOVERY_20261030.md) · [独立工程环境](docs/SANDBOX_GATEWAY.md) |
| 工作区与场景实验 | [项目、父子任务与实验用法](docs/PROJECT_WORKBENCH_SCENARIOS_20261031.md) |

默认是本机单用户部署。任务和成果保存在本地 SQLite 与文件目录。调用已配置的外部模型、搜索或其他服务时，相应输入会发送到该服务。源码仓库只包含项目代码、测试和文档等开发资料，个人智能体、数据库、凭据和聊天附件存放在本地。迁移前请停止服务并一起备份数据、配置和配套加密密钥。

前端使用 **React、TypeScript 和 Vite**，后端使用 **Python、FastAPI、SQLAlchemy 和 Alembic**。后台 Worker 调度执行并恢复未完成的任务。源码安装后可通过 `scripts/manage.py check` 运行代码检查、后端测试和生产构建，通过 `scripts/browser_check.py` 运行隔离浏览器测试。 [架构文档](docs/ARCHITECTURE.md) · [本地 API 文档](http://127.0.0.1:8000/docs)
