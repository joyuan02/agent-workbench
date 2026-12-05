# MAC 项目工作流开发规格

本文从 v0.15.0（`be7013f`）记录项目工作流的定义、交接和验收设计。以下为 v0.19.0 的变更复审入口与执行约定。

## v0.19.0 变更复审

在**项目 → 工作流 → 运行历史**选择一轮已验收运行，再选**发起变更复审**。已有静态资料沿用基线里的确切版本，替换的资料由用户选定。预检根据冻结输入和已登记依赖列出变化、下游影响和待确认项。外部步骤与人工步骤需要本轮重新处理。

默认运行所有当前步骤。选择**仅重跑受影响步骤**后，平台只沿用能从成功执行记录核实的中间成果。资料范围、智能体和 Skill 版本、任务指令以及上游版本须一致。启用外部工具、使用一次性授权、承担独立职责或提交给人工审查的步骤会重新执行。每轮仍需提交新的人工输入和确认决定。沿用记录链接到原始执行以及原成果版本，本轮用量只统计本轮发生的调用。

运行结束后可用**比较运行**并排核对来源、成果版本和人工决定。成果正文的变化来自内容校验值，具体结论可打开原成果对照。

## 1. 产品范围

用户可以从空白、模板或现有父子任务搭建工作流，指定自己的智能体和人工节点，预检后运行。平台负责按依赖推进、按版本交接成果、收集人工输入与验收决定，用户可以从项目页面回查完整记录。首个示例模板为「方案评审」。模板中的提案、举证、复核是职责，用户自行分配执行者。

第一阶段交付 DAG 步骤编辑、模板发布与复制、顺序和并行执行、人工输入、成果确认、失败重试、运行取消、历史版本与验收入口。运行中修改业务条件、影响分析和增量重跑属于第二阶段。智能体模板库和创建专家入口属于第三阶段。

## 2. 现有代码与扩展点

| 入口 | 实现要求 |
| --- | --- |
| `backend/workbench/conversations/registry.py::create_conversation` | 创建标准工作区会话及 Issue。智能体节点与人工节点各自对应可导航的工作区任务。导入父子任务时复用原会话 ID。 |
| `backend/workbench/conversations/service.py`、`inputs.py`、`routing.py` | 复用显式步骤编译、成员快照、资料验证和排队。抽出内部入口，允许项目流程传入已冻结配置和已解析的输入来源。每个智能体节点是一轮现有会话执行。 |
| `backend/workbench/conversations/dispatch.py` | 继续将 `ConversationExecution` 分发至底层 `WorkflowRun`、`IssueRun`。现有分发按一个会话执行对应一个底层运行组读取。项目级运行另建记录，保持这一关系和现有任务 API。 |
| `backend/workbench/runtime/delivery_publication.py` | 沿用正式成果发布、回帖、来源记录和工作检查。会话步骤默认成果槽是步骤的 `key`。工作流定义的命名输出映射到该显式步骤，避免在项目层查找全局 `result`。 |
| `backend/workbench/runtime/delivery_routes.py`、`backend/workbench/assurance/service.py` | 把成果审查与采纳的校验抽为领域函数。工作流确认节点调用同一校验，再分别记录工作流决定与任务台账。 |
| `backend/workbench/worker.py` | 增加一次有界的状态推进。复用 Worker 心跳、认领租约、控制命令和现有执行器。等待人工节点只保留数据库状态。 |
| `frontend/src/projects/ProjectWorkspacePage.tsx` | 增加「工作流」视图，复用项目上下文、任务跳转、成果预览与既有 API 客户端。 |

## 3. 数据与版本

新增模块 `backend/workbench/project_workflows/`。字段沿用现有 UUID 和时间戳约定，关系 ID 用外键，版本化定义与快照用有 `schema_version` 的 JSON。表名采用以下建议，迁移从 `0022a20261105` 接续。

| 表 | 关键字段与约束 |
| --- | --- |
| `workflow_templates`、`workflow_template_versions` | 模板身份、名称、`draft_revision`、`draft_definition`、归档时间。版本含 `template_id`、`version`、`definition`、`definition_hash`。`UNIQUE(template_id, version)`，已发布定义不可变。内置样例按固定 key 幂等初始化。 |
| `project_workflows` | `project_id`、可选 `parent_conversation_id`、可选模板版本、名称、`draft_revision`、草稿定义及节点映射、归档时间。启动时把具体定义整体复制至本次运行的快照。模板更新由用户选择应用。 |
| `project_workflow_runs` | `project_workflow_id`、`predecessor_run_id`、`status`、`snapshot`、`snapshot_hash`、`revision`、时间。对 `finished_at IS NULL` 增加部分唯一索引，同一工作流最多一轮活动运行。 |
| `project_workflow_node_runs` | `run_id`、`node_key`、`conversation_id`、唯一且可空的 `execution_id`、`output_artifact_id`、`status`、`reason_code`、`reason_details`、`revision`、状态时间及 `reservation_released_at`。`UNIQUE(run_id, node_key)`。对 `reservation_released_at IS NULL` 时的 `conversation_id` 加部分唯一索引，避免两个工作流同时占用同一任务。整个批次终止后统一释放。 |
| `project_workflow_bindings` | `node_run_id`、`input_key`、可选上游节点、来源类型及对应 ID、`content_hash`。成果使用 `artifact_id` 外键，人工输入指向提交记录，静态引用保存原有对象 ID 与版本范围。`UNIQUE(node_run_id, input_key)`。节点排队后锁定绑定。 |
| `project_workflow_submissions` | `node_run_id`、`kind`、结构化内容或 `artifact_id`、`content_hash`、决定、备注、未决项、时间。人工输入与确认各节点各自最多一次有效提交。新决定使用新运行或新节点记录。 |
| `project_workflow_commands`、`project_workflow_events` | 命令持久化 `scope_id`、`idempotency_key`、`request_hash`、结果标识，`UNIQUE(scope_id, idempotency_key)`。事件用递增 ID，并索引 `(run_id, id)`。事件只保存 IDs、状态和可公开原因。 |

### 节点定义

- `agent` 用 `role_key`、指令、依赖、命名输入、命名输出。第一版每节点执行一个显式 `TaskStep`，对外最多一个正式输出。逻辑输出名可自定义，运行时映射到该任务步骤的成果槽。
- `human_input` 定义文字、数字、布尔字段及必填约束。提交后保存不可变记录，后端按固定格式传给有显式输入连线的下游。人工文本按用户提供的资料处理。
- `review` 定义待审成果、确认选项和最终确认标记。可有多个中间确认点，只有一个最终确认点。审查节点引用具体成果，业务采纳指向最终审查通过的成果版本。
- `depends_on` 只控制何时可以继续。`inputs` 另存本节点读取的静态引用或 `node_key + output_key`。引用某个输出时，其生产节点须为控制依赖的上游。须批准后才能读的交接，再显式依赖对应的审查节点，且该审查节点必须审的是同一输出。
- 模板可声明角色互斥，用 `Agent.id` 比较提案人和复核人。绑定保存 `agent_version_id`，启动时确认版本归属和可用性。模板发布、复制与导出只包含定义，项目绑定、私有资料、服务凭据和运行历史留在原项目。

定义校验可复用 `framework/graph.py` 的有向图检查思路。保存草稿时检查 schema 和节点标识。发布时校验所有职责引用、节点类型、环和悬空输入，要求最终确认点可从每个必需节点到达。预检还验证本项目是否绑定了模板声明的全部职责。第一版节点总数上限 30，每个智能体节点限制 20 个成果输入与 20 个附件引用，交给现有校验处理混合输入的体积限制。节点和各输入、输出的逻辑 key 使用 `^[a-zA-Z0-9_-]{1,60}$`。第一版每条输入都必需，缺失时在预检或运行时阻塞。

### 最小模板示例

下例可以作为 schema、前端编辑器和 API 集成的同一个测试数据。`sources` 定义每批运行可选用的静态来源名称，实例提交时选择具体对象。`bindings` 是实例配置独立字段，形如 `{"author":"<agent_version_id>","reviewer":"<agent_version_id>"}`。

```json
{
  "schema_version": 1,
  "roles": [{"key":"author","label":"提案"},{"key":"reviewer","label":"复核"}],
  "distinct_roles": [["author","reviewer"]],
  "sources": [{"key":"brief","kind":"material"}],
  "nodes": [
    {"key":"draft","kind":"agent","title":"提出方案","role_key":"author",
     "instruction":"按项目目标提出候选方案。","depends_on":[],
     "inputs":{"brief":{"source_key":"brief"}},"output_key":"proposal"},
    {"key":"review","kind":"agent","title":"独立复核","role_key":"reviewer",
     "instruction":"逐条复核约束并提交建议。","depends_on":["draft"],
     "inputs":{"proposal":{"node_key":"draft","output_key":"proposal"}},
     "output_key":"report"},
    {"key":"accept","kind":"review","title":"最终验收","depends_on":["review"],
     "inputs":{"candidate":{"node_key":"review","output_key":"report"}},
     "review_input_key":"candidate","final":true}
  ]
}
```

`human_input` 另有 `fields` 数组及 `output_key`。每字段含 `key, label, type, required`，类型取 `text/number/boolean`，数字可声明 `min/max`，文字可声明 `max_length`。使用 `{node_key, output_key}` 引用整份提交。人工输入的内容、顺序和指纹随提交冻结，下游不会拼接成流程指令。

## 4. 四条用户路径

1. **从模板创建。** 用户选已发布版本，填写项目目标和约束，绑定角色，确认要创建的任务。实例化要么完整创建流程和工作区任务，要么全部回滚。空白流程可交互增删步骤并保存。两者共用编辑器。节点稳定 key 对应唯一会话；草稿移除节点时仅移除映射，已创建任务及历史继续保留。对新增节点可以选择现有任务或随保存创建新任务。
2. **从父子任务建立。** 默认预览同项目、未删除、未归档的直属子任务，显示已有成员与已登记的执行依赖。用户确认节点映射和成果连线。任务标题或顺序只用作显示，所有交接来源由用户明确。原有消息、台账和业务状态保留。每个智能体节点在映射中保存其 `ConversationMember.id`。绑定现有任务时优先复用同一 `Agent.id` 的活跃成员；新增成员须在保存前预览，用户确认后用现有成员服务新增。指定角色版本只应用于流程快照，普通任务成员配置沿用原行为。若流程启动会影响现有草稿或活动执行，预检指出具体冲突。
3. **预检和运行。** 预检列结构、角色、资料、权限和目标节点错误，可一次返回多个问题。启动依赖 `expected_revision` 和 `preview_hash`。同一事务里验证最新状态、创建运行及节点、占用相关会话；模型调用由现有 Worker 异步执行。
4. **验收和复用。** 结果页同时显示产物、未决项和人工决定。用户可把流程定义保存成新的模板。已有模板版本和历史运行可打开；再次运行时生成独立批次。

## 5. HTTP 接口

统一 `/api` 前缀、既有鉴权、错误封装和事务依赖。客户端沿用 `Idempotency-Key`。同一 key 与相同正文返回原操作结果，正文不同返回 `409`。草稿编辑使用 `expected_revision`。批次命令与节点命令持久化去重。

| 方法与路径 | 请求与响应 |
| --- | --- |
| `GET/POST /workflow-templates` | 列模板，或新增用户模板草稿。 |
| `PUT /workflow-templates/{id}/draft` | `expected_revision, definition`，返回草稿版本。 |
| `POST /workflow-templates/{id}/versions` | `expected_revision`，发布不可变版本并返回 `version_id`。 |
| `GET/POST /projects/{id}/workflows` | 列项目流程，或以 `empty/template/import` 模式创建。导入与模板创建消费预览生成的 `preview_hash`。 |
| `POST /projects/{id}/workflow-setup-preview` | 模板版本或父任务 ID、角色和任务映射；返回拟创建/复用的会话、默认绑定、冲突与指纹。 |
| `GET/PUT /project-workflows/{id}` | 读取或保存图定义、角色绑定和任务映射。`PUT` 带 `expected_revision`，只修改草稿。 |
| `POST /project-workflows/{id}/run-preview` | `expected_revision, static_bindings`；返回 `errors[]`、`warnings[]`、节点摘要、解析后的版本 ID、`preview_hash`。预检失败的响应仍包含全部已知问题。 |
| `POST /project-workflows/{id}/runs` | `expected_revision, preview_hash, static_bindings`；成功返回 `202` 与 `run_id`。配置有变化返回 `409 preview_stale`。 |
| `GET /project-workflows/{id}/runs`、`GET /project-workflow-runs/{id}` | 历史与聚合详情。详情包括节点状态、输入来源、成果、工作检查、当前需处理事项及支持的命令。 |
| `GET /project-workflow-runs/{id}/events?after={event_id}` | 按 ID 返回事件增量和下次游标。第一版用现有轮询模式，刷新页面可接续。 |
| `POST /project-workflow-runs/{id}/nodes/{key}/submit` | `expected_revision, values`，提交人工表单并返回节点状态。 |
| `POST /project-workflow-runs/{id}/nodes/{key}/decision` | `expected_revision, artifact_id, expected_hash, action, note, unresolved_items`；`action` 为 `approve/accept_with_conditions/request_changes`。退回时附目标节点及修改说明。 |
| `POST /project-workflow-runs/{id}/commands` | `expected_revision, action, node_key?`。支持 `cancel`、`retry_failed_node`、`recheck_blocked_node`、`continue_node`。最后一项仅用于底层可继续的执行，复用现有预算和执行控制。材料变更或退回修订通过下一批运行处理。 |

修订批次复用 `run-preview` 与 `runs`，两者都接收可选 `predecessor_run_id`。后端只接受同一工作流中已终止的前轮，保存已经确认的退回意见及指定目标。`static_bindings` 使用 `source_key → {kind, id, version?, scope?}`，其中附件由服务端按现有 `AttachmentRef` 校验。`run-preview` 返回 `valid, preview_hash, workflow_revision, errors, warnings, nodes`，`valid=false` 时 `preview_hash=null`；启动只接受有效预检的相同业务参数。每个节点响应返回 `key, status, revision, conversation_id, execution_id, inputs, output, reason, available_actions`。`reason.details` 只返回可以展示给当前用户的对象标识和说明。

错误建议统一为 `code, message, node_key?, input_key?, source_id?`。优先实现 `invalid_graph`、`task_busy`、`role_binding_required`、`model_unavailable`、`input_not_ready`、`input_scope_denied`、`missing_output`、`preview_stale`、`review_stale`、`acceptance_blocked` 和 `worker_incompatible`。前端按 `code` 提供修复入口。

## 6. 执行、输入与并发

### 6.1 快照与启动

预检禁止调用模型以及写入用户任务状态。生成规范化 JSON 指纹，包括工作流草稿版本、定义、相关任务配置版本、选定角色及 Skill/用途卡版本、连接配置版本、资料版本与范围、项目背景和本次明确使用的共享参数版本。排除时间戳、前端筛选状态和密钥。启动在现有 `lock_graph()` 串行区内重算指纹并建立占用。角色绑定固定到指定版本，发布角色的新版本后可在下一批显式替换；预检后发生的资料与其他实际配置变更会使预检失效。运行配置存内部快照，API 返回脱敏摘要。

实现时显式处理两个现有行为。`actor_snapshot()` 会查最新版，加入项目流程专用的「按指定版本冻结」入口，普通任务延续原版本同步语义。`activate_execution()` 会解析恢复意图、继承部分任务配置并可能刷新输入，抽取公共编译与排队逻辑，在流程模式使用冻结请求、指定成员和 `TaskStep`。通过独立上下文、显式引用白名单及空记忆选择限制初始输入；工作检查与已选经验通过现有接口冻结。项目背景和共享参数按显示给用户的独立开关纳入快照。正文中的 `@` 作为用户资料传给执行者。

权限快照区分配置和运行授权。所选 `AgentVersion` 声明的能力，与预检/启动时当前配置允许的能力取交集后冻结；实际执行继续取当前授权交集。预检使用不带执行 ID 的快照读取，禁止消费 `execution_id="next"` 的一次性授权。需要一次性授权的节点，在启动批次时要求用户明确绑定到指定节点，预先分配该节点仍未排队的执行 UUID。真正排队时用该 UUID 在同一事务绑定，校验授权仍然有效。若同一智能体有多个节点需要同一项一次性授权，预检报告冲突，并提示使用分批运行或调整授权范围。流程未明确选择的待绑定授权不由流程自动消费。

### 6.2 节点推进

1. Worker 在短事务选取有限批量活动流程，检查控制依赖是否到位。没有依赖的节点可并发进入就绪状态。人工节点进入等待并发布可处理事件。
2. 智能体节点按上游节点的 `execution_id → IssueRun → producer_step → Artifact` 解析正式成果。精确匹配本批次、生产步骤、逻辑输出槽和结构要求。中断件、草稿、其他批次及未获权限的引用均拒绝。必需成果缺失或匹配有歧义时记录 `missing_output` 或对应错误，留在阻塞状态。
3. 将输入从工作流绑定传入现有引用校验与冻结入口。明确指定项目背景、附件解析版本与范围、成果及人工提交。对附件沿用现有会话归属规则，在目标任务选择附件。共享参数只读当前批冻结值。平行分支之间仅通过显式引用交换资料。
4. 用稳定请求键（如 `project-flow:{node_run_id}`）创建会话执行。绑定、排队、`execution_id` 和事件在同一事务提交；任一步失败则回滚。显式登记该执行为任务的本轮主执行，让看板、成果页和调用记录对齐；启动该节点时创建其本轮 `TaskCycle`。用状态/版本的条件更新和唯一约束收敛多个 Worker 同时推进的情况。提交后由现有调度认领，沿用租约 token 控制成果写入。等待人工期间释放 Worker 和数据库事务。
5. 通过原生运行结果更新节点状态。成功但缺少所需成果视为阻塞。上游失败的后继显示 `upstream_failed`，独立分支继续。前置业务规则不满足时显示具体问题，由用户处理。

选用已发布角色版本和本轮输入快照，并在排队、模型调用或受限读取前复用现有权限核验检查当前撤销、任务删除、连接禁用及资源范围。配置变更造成冻结运行不可用时明确阻塞或要求重新预检。流程连线本身不产生授权。联网沿用现有角色、任务与 Tavily 连接配置。业务项目动作与状态变更使用平台命令。由工作流排队的 `ConversationExecution.plan` 标记项目运行及节点；在现有任务自动复核和动态交接入口识别这个标记，由流程图统一排队。会话任务的启动、改成员、移除、删除等既有入口应共用占用校验，开跑后用户在工作流页操作该轮运行。同一节点发生预期可处理错误时写阻塞状态及原因，之后推进其他节点；编程错误记录日志并回滚该轮事务。

前后端区分固定配置和后续结果。创建批次时冻结参与者及静态输入；只给尚无 ID 的上游输出保留待解析声明。节点就绪后写入精确成果 ID、内容指纹及来源。下游必须在持有这些绑定之后才进入 `queued`。如果在下游启动前修订了上游产物，后台校验以已冻结绑定及相应确认版本为准，界面显示已有更新；用户通过新批次采用更新。

### 6.3 状态和恢复

| 对象 | 状态及行为 |
| --- | --- |
| 智能体节点 | `pending → queued → running → succeeded`。阻塞为 `blocked`，可在原因消除后重新校验。失败为 `failed`，可使用原执行的失败重试。 |
| 人工节点 | `pending → awaiting_input/awaiting_review → succeeded`。拒绝进入 `changes_requested` 并保存原始输入和意见。 |
| 批次 | 对外聚合为 `running / needs_attention / cancelling / completed / changes_requested / cancelled`。详情保留每节点状态。待确认和失败属于仍可处理的活动批次。最终确认通过、必需节点完成后才置 `completed`。 |

底层 `partial` 与 `failed` 映射为节点失败，保存可重试原因及已提交成果。暂停和用量耗尽映射为待处理，复用底层继续执行命令。待上游的节点可以由 Worker 自动解除 `upstream_failed` 阻塞；读取范围、缺成果等阻塞在用户操作后复验。`retry_failed_node` 只对批次仍为活动、该节点失败且未发布正式输出的情况开放。已经交付而需要改稿时发起修订批次，保留被下游使用的版本。

批次聚合顺序取已终止、终止请求、可执行工作、待人工操作或阻塞。独立分支继续执行时，批次可为 `running`，待办列表仍显示等待项。人工提交或确认成功后同一事务把节点设为 `succeeded`，Worker 之后处理其后继。取消请求成功持久化后才传递到底层执行，`changes_requested` 同样先写停止推进的意图和退回详情。底层仍有活跃执行时保持 `cancelling`，全部收尾后按停止意图终止为 `cancelled` 或 `changes_requested`。已发布成果和既有人工记录保留。

取消先挡住新排队，未启动节点直接取消，已启动节点走现有取消命令。待运行终止并保留已发布成果后释放任务占用。活跃批次中的普通「开始运行」、拖动触发运行、项目移动、归档与删除走相同占用检查；历史记录可随时打开。任务阶段继续表达看板业务进展，项目流程状态单独展示。

技术重试必须保留现有执行 ID、输入绑定、智能体版本和已消耗调用记录。当前会话的 `retry_execution()` 会刷新运行者配置，项目流程需增加复用旧快照的路径并重新验证当前权限；换版本使用新批次。未知的远端调用结果继续使用现有 `unknown` 记录。数据库命令和节点提交可以做幂等，远端模型请求的网络中断仍可能造成重复计费，记录既有消耗并由用户选择重试。超出本轮预算走现有预算提示与控制。

## 7. 人工确认与成果采纳

确认页显示成果版本、具体引用、工作检查、未决项及现有阶段阻塞。服务端在同一事务验证节点待确认、用户所看 `artifact_id` 和 `expected_hash` 匹配、来源可读，再执行决定。允许确认的版本来自该节点的冻结输入；如果同一批次的生产步骤已经发布替代版本，确认返回 `409 review_stale`。在当前批次已经绑定输入后，新批次的同名成果不会自动替换当前引用。

- `approve` 记录当前确认的成果。中间确认通过后释放对应后继；最终确认复用现有成果采纳与台账校验。
- `accept_with_conditions` 要求填写仍开放的事项、理由和后续处理。必需核算、必要资料等既有硬条件仍按现有台账规则验证。允许用户承担的风险绑定当前成果 ID。
- `request_changes` 保留原批次结果与退回意见，停止推进，待活动节点收尾后把本轮标为退回。提供「发起修订批次」，复用选定定义与现有角色绑定，并将意见发给指定节点。第一阶段以新批次运行，依赖分析和安全复用未改动节点留给第二阶段。

中间批准与最终业务采纳各有独立记录。编辑台账、恢复历史成果或任务标记完成，都不会隐式提交项目确认。历史确认以所见版本为准，并显示是否已有新成果。

## 8. 前端交付

- 在具体项目添加「工作流」，可从父任务打开对应流程。首屏显示流程、最近运行和待处理节点，避免和任务看板重复列出所有执行字段。
- 编辑器包括步骤列表、角色选择、依赖和输入来源选择、输出名称及确认设置。默认折叠运行参数；小问号说明「什么时候运行」「会读取什么」。预检后集中显示所有可处理问题。
- 运行页展示状态、执行者、输入版本、成果版本、原因与下一步。点击节点打开原任务或成果；独立分支并排或按同一组展示。人工输入、确认、重试和取消由后端返回的允许操作与版本控制。
- 运行历史显示模板版本、角色版本、批次、决定、失败原因和前后批关系。URL 保留项目与运行标识，刷新后回到同一历史页。

## 9. 开发顺序和验收

| 顺序 | 交付 | 最小验收 |
| --- | --- | --- |
| 1 | Alembic、版本化定义、模板、项目流程及导入/创建 | 循环或悬空引用报错。发布新模板后历史版本指纹一致。导入保留原会话和历史；创建失败时无半套任务。 |
| 2 | 预检、冻结快照、会话占用和排队桥接 | 两个并发启动只有一个活动批次。预检后改流程定义、重新绑定角色或改变实际资料时返回 `409`。同一启动 key 返回同一运行。冻结后修改草稿，尚未开始的节点仍用本批次保存的配置。 |
| 3 | 成果交接、人工节点、取消与重试 | 并行不泄露相邻分支资料。只绑定本批指定的成果。确认期间重启 Worker，等待和已提交决定均可恢复。确认并发与取消竞争只产生一个有效结果。失败重试不改快照、不重跑成功分支；已撤权限节点不可继续。 |
| 4 | 项目界面、端到端与升级 | 两组不同的用户自建智能体运行同一模板。完成、缺资料、退回、重试可在 UI 操作。第三人能从采纳决定定位实际使用的报告、据以审查的版本及未决项。 |

专项测试至少覆盖下列场景。

- **交接与来源。** 两路并行各读不同输入，汇总节点只读取指定两份成果。旧批次存在同名输出，缺新的正式结果时阻塞。等待期间删除来源、撤权限、关闭连接，均由后端作出拒绝或阻塞。
- **版本与幂等。** 模拟在节点排队事务提交前、提交后和成果发布后中断，重启不重复建节点、消息或任务。重复发送确认只记一次，错版本返回冲突。
- **业务规则。** 检查完毕但存在硬约束失败时，界面允许交付评审报告，同时拦截正式采纳。退回后的修订批次能回查原成果与意见。旧任务的私聊、附件、审批、手动停止、有限复核与实验按原入口通过回归测试。
- **试用项目。** 用「社区二手书交换日」基线跑完提案、举证、复核、修订、综合评议与人工验收。并用隔离环境的确定性响应覆盖「两名志愿者、单台签到、36 户、每户三分钟、保留三十分钟交换」得到 `138 > 120`，最终保持待实测事项，验收结果符合用户决定与硬规则。在隔离环境再用两组自建智能体配置试跑，记录发生的手动操作次数及问题。
- **发布。** 先备份数据库、密钥与本地文件，对副本运行迁移和外键检查。检查既有对话、附件、智能体、凭据与成果可读，执行全量后端回归、前端类型检查、构建和浏览器端到端测试。此方案改变 Worker 推进和会话占用规则，执行协议从 10 提到 11，停止旧 API 和 Worker 后一并部署。正式验收前检查 Worker 心跳、混版数、工作流页和现有任务页。回滚优先使用经过演练的备份恢复，保留切换时段新增运行与数据供核对。

## 10. 后续阶段的接口边界

**第二阶段，变更复审。** 建立可反查的版本引用索引，将输入绑定扩展至共享参数的具体键、公式依赖、附件范围和场景实验结果。变更比较返回旧/新版本、直接及传递引用、影响原因。仅当能追溯到已登记引用时标记为确定影响；智能体推荐的间接影响存为待确认意见。用户确认后建立新批次，未受影响且继续可读的成果标记为复用，受影响节点重跑并重新通过对应确认。A/B 结果展示指标、约束、来源和未决项差异。用手工流程作基线，统计耗时、交接操作、重跑节点和遗漏的必审问题。

**第三阶段，用户方法沉淀。** 新增独立的智能体模板版本，保存指令、SOP、Skill 建议、适用场景和试跑样例。复制或由用户选用的「智能体设计专家」生成后都进入同一可编辑草稿。用户配置自己的模型与权限，通过现有单步骤成对比较后决定是否发布 `AgentVersion`。流程模板只声明职责和运行要求。验收覆盖两种模板独立升级、跨项目替换执行者以及导出包的内容检查。
