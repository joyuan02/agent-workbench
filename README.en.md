# MAC · Multi-Agent Collaboration Workbench

[简体中文](README.md) · [English](README.en.md) · [Changelog](CHANGELOG.md)

MAC is a locally run workbench for coordinating AI agents you create. Give each agent its own model, instructions, procedures and Skills. Turn repeatable work into project workflows, then review each deliverable and the evidence behind it in the same workspace.

[Try a workflow](#try-a-workflow) · [Quick start](#quick-start) · [Setup and developer guides](#setup-and-developer-guides)

## What you can do with MAC

| Feature | How to use it |
| --- | --- |
| **Create your own agents** | Configure agents for research, evidence checking or independent review. Try them in private chat before assigning them to a project. |
| **Run project workflows** | Organize tasks and materials in projects, split work into parent and child tasks, and build workflows from a template, a blank definition or existing child tasks. Choose who executes each step, when it runs and what it receives. |
| **Review sources and deliverables** | Select reading ranges in PDFs, Word files, spreadsheets, images and other attachments. Assign a separate agent to independently review a deliverable, then bring the review back into the original task. |
| **Compare strategies in scenario experiments** | Compare rule-based strategies or run agents in the same defined scenarios. Inspect actions, execution traces and goal attainment under those assumptions. |
| **Connect to QQ** | Start and check approved workflows through a coordinator bot, and optionally assign separate QQ bot identities to selected agents. [QQ setup guide](docs/QQ.md) |

Use private chat for a question. For one-off collaboration, mention agents with `@` in a task and preview the plan before running it. Use a project workflow when the job needs to be repeated, needs automatic handoffs or ends with a human decision.

## Try a workflow

Suppose you want to compare two check-in plans for an event:

1. Create a project in **Workspace (工作区)**. Record the estimated attendance, venue and number of volunteers.
2. Open **Workflows → New Workflow (工作流 → 新建工作流)** in the project and choose the built-in **Proposal Review (方案评审)** template. Assign your agents to propose, check evidence and review independently. Use different agents for the proposal and independent review.
3. Run preflight and start. One agent drafts a plan, two agents check evidence and constraints in parallel, and the drafting agent combines their findings into a revision. Each step receives its designated upstream deliverables.
4. Open **Final Review (最终验收)** to inspect the report, trace the original proposal and objections, and accept the result or request revision. A workflow can also include a human input step when it needs new information.

Open **Usage and Handoffs (用量与交接)** to inspect execution, wait times and source versions. When conditions change, start a **Change Review (变更复审)** from an accepted run. Preview the impact, then compare deliverables and decisions from the two runs. You can opt in to reusing eligible intermediate results, with fresh acceptance for each run. You can also reuse the same template with another set of agents. [Project workflow specification](docs/PROJECT_WORKFLOW_SPEC.md) · [Deliverable review and scoped learning](docs/work-assurance.md)

## Quick start

### Install the Windows desktop app

The Windows x64 installer includes the local runtime. On first launch, create a workspace or import an existing one. The desktop app lets you grant folder access for a specific project. [Desktop setup, migration and local files](docs/desktop.md)

### Run from source

Installing from source requires **Git, Python 3.12+ and Node.js 22.12+**. In Windows PowerShell:

```powershell
git clone https://github.com/joyuan02/agent-workbench.git
cd agent-workbench
py -3.12 scripts/manage.py setup
.\.venv\Scripts\python.exe -X utf8 scripts/manage.py start
```

On macOS/Linux, use `python3.12 scripts/manage.py setup`, followed by `.venv/bin/python -X utf8 scripts/manage.py start`. Open the [local workbench](http://127.0.0.1:8000). On Windows, you can also use `start-workbench.cmd` once the frontend has been built.

- **Explore the interface.** Create an agent in **Agents (智能体)**, select the demo model, and send a message in a new **Private Chat (私聊)** to see how execution and delivery work.
- **Run a real project.** Under **Runtimes → Model Connections (运行时 → 模型连接)**, add the service base URL, model ID and API key. Then configure your agents. The model provider may charge for calls. [Model connection guide](docs/CHANNELS.md)

Basic chat, tasks and project workflows run without Docker. Docker is used for optional features such as Office conversion. Closing the browser leaves the background services running. Replace `start` with `status` or `stop` to check or stop them. The interface and most linked feature guides are in Chinese.

## Setup and developer guides

| Area | Guide |
| --- | --- |
| Agents and Skills | [Platform Skills](docs/PLATFORM_SKILLS.md) · [Skill imports](docs/SKILL_INSTALLS.md) · [Two-way bindings](docs/STUDIO_BINDINGS_20261101.md) |
| Attachments and image analysis | [Formats, reading ranges and citations](docs/ATTACHMENTS.md) · [Parser and OCR setup](docs/attachment-parser/README.md) · [Office conversion](docs/ATTACHMENT_DOCKER_20261028.md) |
| Web search and engineering | [Tavily search](docs/WEB_EXECUTION_RECOVERY_20261030.md) · [Separate engineering environment](docs/SANDBOX_GATEWAY.md) |
| Workspace and scenario experiments | [Projects, parent and child tasks, and experiments](docs/PROJECT_WORKBENCH_SCENARIOS_20261031.md) |

MAC defaults to a local, single-user deployment. Tasks and deliverables are stored in SQLite and local files. When you use a configured external model, search provider or other service, the relevant inputs are sent to that service. Your agents, database, credentials and attachments are stored locally. Before moving an installation, stop the services and back up the data, configuration and matching encryption key together.

The frontend uses **React, TypeScript and Vite**. The backend uses **Python, FastAPI, SQLAlchemy and Alembic**. A background Worker schedules execution and resumes unfinished work. After setting up from source, run `scripts/manage.py check` for code checks, backend tests and a production build, or `scripts/browser_check.py` for isolated browser tests. [Architecture](docs/ARCHITECTURE.md) · [Local API reference](http://127.0.0.1:8000/docs)
