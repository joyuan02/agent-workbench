# MAC · Multi-Agent Collaboration Workbench

[简体中文](README.md) · [English](README.en.md)

**Agent Workbench · v0.17.0**

MAC is a multi-agent collaboration platform for personal use. Break a goal into tasks, assign responsibilities and models to AI agents, and arrange sequential handoffs, parallel analysis, or peer review. Manage source material, follow execution, and review deliverables in one workspace.

The platform brings **projects, tasks, agents, reference material, and execution records** together. It is useful for recurring research, comparing proposals, working with documents, and exploring how multiple agents collaborate.

[Quick start](#quick-start) · [Example workflow](#example-workflow) · [Optional features](#optional-features) · [Development and documentation](#development-and-documentation)

The interface currently uses Chinese labels. Navigation instructions below include those labels; most linked reference documents are also in Chinese.

v0.15 adds [work assurance and scoped experience](docs/work-assurance.md): explicit skill selection, evidence-bearing delivery checks, local calculations with units, versioned review/revision tasks, and owner-reviewed experience updates. Reanalysis can retain original sources and user requirements while excluding previous assistant answers. These checks distinguish structural compliance from factual verification and human acceptance.

## What you can do

Open a project's **Workflows (工作流)** to build a flow from scratch, from a template, or from parent and child tasks. Assign your own agent versions, pass specific deliverables between steps, and record human inputs and acceptance decisions for each run. See the [project workflow guide](docs/PROJECT_WORKFLOW_SPEC.md).

- **Research and reports**: Have a researcher gather material, a reviewer check the evidence, and a writer assemble the findings. Keep sources and each agent's deliverables.
- **Compare proposals and prepare decisions**: Ask agents for independent perspectives, then have another agent synthesize them, with explicit control over shared inputs.
- **Analyze documents and reference material**: Upload files, select pages, worksheets, or excerpts, and ask questions about specific material with references you can revisit.
- **Track projects and review deliverables**: Organize tasks by project, split them into parent and child tasks, and inspect progress, agent activity, and earlier results.
- **Run rule-based strategy experiments**: Compare strategies under defined budgets, actions, and goals, or let agents participate and inspect each step.
- **Collaborate on code**: After configuring a separate execution environment, allow authorized agents to read code, edit files, run checks, and collect outputs.

## Core features

### Projects and tasks

Create projects with background notes, assign tasks to them, and filter by project, task title, MAC task ID, stage, or execution status. Navigate parent and child tasks through the breadcrumb and child-task list. Preview the affected tasks before moving a parent and its descendants together.

Each task has its own discussion, owner, participating agents, and deliverable history. The information panel provides an overview, child tasks, agents, deliverables, and linked experiments. Project background can be included explicitly; its content is captured when execution is submitted, so later edits do not rewrite that execution's input.

### Configurable agents

Define each agent's instructions, responsibilities, procedures (SOPs), Skills, model connection, and available capabilities. Agents can use different models, and you can open multiple separate private conversations with the same agent.

Import versioned Skill packages from Markdown, ZIP, `.skill` files, folders, or public GitHub links, retaining their source information. Access to web search, reference material, and engineering tools depends on both platform permissions and the current task's scope.

### Collaboration and execution control

Use `@agent` mentions to arrange sequential handoffs, parallel analysis followed by synthesis, repeated agents, and supported conditional handoffs. Preview the plan to check participants and ordering before submission, then start the workspace task when ready.

Execution supports streamed responses, pause, resume, cancellation, and retry after failure. Private conversations provide a stop control during execution. Inputs, the agent and model versions actually used, tool receipts, usage records, and deliverable versions remain available for review.

Choose the current discussion, explicitly selected inputs, or a strictly independent context. You can also reference specific messages and deliverables from other tasks. Assigning tasks to the same project does not automatically share every conversation.

### Attachments and source references

Supported formats include TXT/MD, images, PDF, DOC/DOCX, XLSX, PPTX, and ZIP. Preview originals and extracted content, select pages, slides, worksheets, cells, or archive members, and use fixed versions and ranges in a task.

Images and scans can use local OCR. An image-capable model is required for image and chart analysis. Reading records distinguish initial context loading, tool-based retrieval, and image submission; valid references can take you back to the corresponding source location.

Multi-format parsing, OCR, and legacy Office conversion require the optional dependencies described below. See the [attachment guide](docs/ATTACHMENTS.md) for format-specific behavior and limits.

### Unified scenario experiments

Open **Scenario Experiments (场景实验)** from the workspace. Use negotiation, project delivery, inventory, or custom templates, and configure initial state, actions, resource bounds, and goals through forms.

| Mode                           | How it runs                                                                                              | What it helps you inspect                                   |
| ------------------------------ | -------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------- |
| Rule-based strategy comparison | A local program applies the supplied actions and rules without model calls                               | Strategy outcomes under the same initial conditions         |
| Agent participation            | Each trial receives a separate environment, task, and execution, with model calls recorded as they occur | Observations, actions, rule compliance, and goal attainment |

Compare multiple cases and plans, repeat trials, include fixed rule-based baselines, and save templates with version snapshots. Results distinguish execution completion, rule validation, and goal attainment, with step-by-step traces and explanations of unmet goals. Link an experiment to a task and explicitly adopt its results as task material.

The negotiation template currently uses rule-based policies such as fixed offers and gradual concessions. Simulation results apply only to the configured rules and assumptions; they do not represent real-world success rates.

## Example workflow

Suppose you want to compare three product proposals and produce a report:

1. **Prepare agents**: Create `Researcher`, `Reviewer`, and `Writer`, give each a responsibility, and select their model connections.
2. **Organize inputs**: Create a project with background and evaluation criteria, add a task, upload the relevant documents, and choose the material to reference.
3. **Arrange collaboration**: Select agents through the `@` picker, enter a plan such as the examples below, inspect the plan preview, and start execution.
4. **Review deliverables**: Inspect individual responses, sources, and the final output. Start another round for revisions while retaining earlier versions.

Sequential handoff:

```text
@Researcher propose options -> @Reviewer review -> @Writer summarize
```

Parallel analysis followed by synthesis:

```text
@Researcher & @Reviewer analyze independently -> @Writer synthesize
```

These examples use the parser's supported `->` and `&` connectors. Agent names must match agents you have created and selected. The planner uses a limited handoff and conditional grammar, so split complex requests into explicit steps and check the preview. Mentions in model-generated response text do not automatically launch new tasks.

## Quick start

### 1. Install and start

A source installation requires **Git, Python 3.12+, and Node.js 22.12+**. The following commands use Windows PowerShell and Python 3.12:

```powershell
git clone https://github.com/joyuan02/agent-workbench.git
cd agent-workbench

py -3.12 scripts/manage.py setup
.\.venv\Scripts\python.exe -X utf8 scripts/manage.py start
```

`setup` creates a virtual environment, installs the main application's dependencies, and builds the frontend. Installation needs internet access to download dependencies. Attachment parsing, OCR, and engineering environments are configured separately as needed.

Open **[http://127.0.0.1:8000](http://127.0.0.1:8000)**. API documentation is available at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs). For later starts on Windows, you can double-click `start-workbench.cmd`; the existing frontend build does not need to be rebuilt each time.

On macOS/Linux, use `python3.12 scripts/manage.py setup`, then `.venv/bin/python -X utf8 scripts/manage.py start`. The optional attachment-parser lockfile currently targets Windows x64 / Python 3.12; other platforms require separate dependency adaptation.

### 2. Configure models and agents

1. Open **Runtimes → Model Connections (运行时 → 模型连接)** and add an API base URL, model ID, and API key. The platform supports Responses and Chat Completions protocols, with configuration entries for GPT, Qwen, Kimi, and compatible services.
2. Open **Agents (智能体)**, create an agent, enter its instructions and responsibilities, choose a model connection, and enable the capabilities it needs.
3. Return to **Workspace (工作区)**, create a project and task, select an owner, enter the requirements, and start execution. You can also try an agent in **Private Chat (私聊)** first.

Do not append `/responses` or `/chat/completions` to the model API base URL. Connection tests and model tasks send requests to the configured service and may incur charges. The demo runtime is for trying the workflow; actual model-generated responses require your own model service configuration.

### 3. Manage background services

```powershell
# Check service status
.\.venv\Scripts\python.exe -X utf8 scripts/manage.py status

# Stop this project's background services
.\.venv\Scripts\python.exe -X utf8 scripts/manage.py stop
```

Closing the browser does not stop the API or Worker. Keep the device running while tasks execute, and use the commands above to check or stop the services.

## Optional features

### QQ robots

Open **Settings → Service connections → QQ Robot** to set up a coordinator and optionally give selected user-created agents their own QQ robot identities. The coordinator can preflight and start approved project workflows and query their status. Authorized users can ask an individual agent for a reply. The workbench retains the full reports and handles human input and acceptance. A workbench operator can send a reviewed step summary through an approved robot in a paired group.

Install the optional SDK from the project folder with `.\.venv\Scripts\python.exe -X utf8 -m pip install -e '.[qq]'` on Windows, or `.venv/bin/python -m pip install -e '.[qq]'` on macOS/Linux. Restart MAC and enter the credentials from the [QQ Developer Platform](https://q.qq.com/). A group administrator adds each robot in QQ, then follows the pairing-code and proof confirmation in MAC. See the [release notes](docs/releases/v0.17.0.md) for setup and commands.

Basic chat and task collaboration do not require Docker. Enable additional capabilities as needed:

| Feature                                              | Requirements                                                                         | Setup guide                                                                                                                                                                                              |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Multi-format attachments, image OCR, and PDF parsing | A separate parser environment and offline models                                     | [Parser installation](docs/attachment-parser/README.md)                                                                                                                                                  |
| Legacy DOC conversion and Office page previews       | Local Docker and the specified converter images                                      | [Office conversion](docs/ATTACHMENT_DOCKER_20261028.md), [page previews](docs/USABILITY_RETRIEVAL_ENGINEERING_20261030.md)                                                                               |
| Web search                                           | A Tavily API key, agent capabilities, and a connection selected for the conversation | Configure Tavily under **Settings → Service Connections (设置 → 服务连接)**, then select it for the task or private chat and allow search. See [web execution](docs/WEB_EXECUTION_RECOVERY_20261030.md). |
| Image and chart analysis                             | A model that accepts images, with its image-input capability configured              | [Attachments and image analysis](docs/ATTACHMENTS.md)                                                                                                                                                    |
| Engineering tools and a full coding executor         | A separate Linux/WSL2 engineering service, required tools, and authentication        | [Engineering environment](docs/SANDBOX_GATEWAY.md)                                                                                                                                                       |

The model API, Tavily, and engineering service use separate credentials. A full coding executor needs its own authentication in the separate environment; it does not automatically reuse a desktop chat login. Web search currently uses Tavily. Searching text within selected attachments does not require Tavily.

## Data and scope

The default deployment is a local, single-user application. Business data is stored in local SQLite and file directories. When a remote model, search provider, or engineering service is used, the required inputs are sent to that service according to its configuration. Team accounts and multi-tenant authorization are not currently provided.

- **Source and personal data are separate**: The repository contains source code, tests, deployment files, and documentation. Databases, credentials, chat attachments, model weights, and private portable bundles are excluded. A fresh installation needs its own model connections and agents.
- **Back up the matching encryption key**: Before migration, stop the services and back up `data/`, `.env`, and the corresponding encryption key. An encrypted database alone cannot restore the original API credentials.
- **Review extraction and generated output**: OCR, document conversion, and model responses can contain omissions or errors. Parsing status, source locations, and tool receipts help with verification.
- **Interpret experiments within their assumptions**: Rule compliance, execution completion, and goal attainment are recorded separately. Conclusions depend on the supplied rules and parameters.

## Development and documentation

The frontend uses **React, TypeScript, and Vite**. The backend uses **Python, FastAPI, SQLAlchemy, and Alembic**. A persistent Worker handles execution scheduling and recovery. SQLite and local files store business records and deliverables; attachment parsing and engineering execution connect through separate runtime environments.

```text
frontend/              UI, interactions, and browser tests
backend/workbench/     API, model connections, scheduling, material, and experiments
backend/migrations/    Database migrations
backend/tests/         Backend tests
platform_skills/       Bundled platform Skill packages
scripts/               Lifecycle, checks, model preparation, and deployment helpers
deploy/                Deployment files, including attachment-conversion containers
docs/                  Feature guides, architecture, and version records
```

After installing the development dependencies, run:

```powershell
# Code checks, backend tests, type checking, and a production build
.\.venv\Scripts\python.exe -X utf8 scripts/manage.py check

# Browser regression tests with isolated data and a local mock model
.\.venv\Scripts\python.exe -X utf8 scripts/browser_check.py
```

Browser checks require ports 8001/8002 to be available. Windows uses an installed Edge browser by default. If it is unavailable, install Playwright Chromium from `frontend/` with `npx playwright install chromium`. Model workflows use a local mock service; some attachment tests require separate parser dependencies.

| Document                                                                          | Contents                                                                      |
| --------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| [Workbench UI and two-way bindings](docs/STUDIO_BINDINGS_20261101.md)             | Skill bindings, project views, board interactions, and theme updates          |
| [Skill import deduplication](docs/SKILL_IMPORT_DEDUP_20261101.md)                 | Cross-platform duplicate detection, import feedback, and package fingerprints |
| [Projects and scenario experiments](docs/PROJECT_WORKBENCH_SCENARIOS_20261031.md) | Task navigation, project background, and experiments in v0.13.0               |
| [Attachment guide](docs/ATTACHMENTS.md)                                           | Formats, selected ranges, image analysis, reading records, and references     |
| [Model connections](docs/CHANNELS.md)                                             | Protocols, connection parameters, and credential management                   |
| [Platform Skills](docs/PLATFORM_SKILLS.md)                                        | Task planning, platform guidance, and capability discovery                    |
| [Execution and context](docs/FRAMEWORK_v0120.md)                                  | Execution control, input scope, and runtime boundaries                        |
| [Architecture](docs/ARCHITECTURE.md)                                              | Module responsibilities, persistence, and recovery                            |

Historical updates and implementation details remain in `docs/`; this page focuses on what the platform does and how to get started.
