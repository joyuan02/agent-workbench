# v0.11.0：可组合框架实现

> 当前版本已将普通功能权限统一到智能体编辑页，下列为 v0.11 历史设计记录。当前入口、运行边界和升级见 [CAPABILITY_CONFIGURATION.md](CAPABILITY_CONFIGURATION.md)。
日期：2026-10-24。基础版本：v0.10.0。所有新增能力都是普通功能，不根据智能体名称、内置 ID 或任务分类分配。

## 用户可以使用的变化

- 设置 → 能力目录：查看计算、交付检查、规则推演，启停功能；同一功能有多份已安装实现时可选择版本。
- 设置 → 权限管理：为任意自建智能体授予功能权限。权限和默认选择分别保存，运行中撤权会阻止后续调用。
- 智能体 → 默认功能：选择角色通常使用的功能，不强制它采用任何 Skill 或协作模板。
- 新建/编辑工作区或私聊 → 本任务的运行配置：临时覆盖模型通道、模型 ID、输出额度和功能，并增加或排除 Skill。角色库中的默认配置不被修改。
- 工作区 → 自定义步骤：自行选择每一步的智能体、要求、等待哪些步骤、读取哪些成果。留空仍可使用任务描述中的 @ 或负责人。
- 运行详情 → 功能调用：查看真正执行的功能、版本、状态与结果。长结果保存原文，智能体按授权清单分页读取。
- 设置 → 离线评估：用相同案例比较两份已有输出，保存规则、内容哈希与检查结果。不会调用模型、自动改指令或发布配置。

工作区、私聊、智能体、运行时四个主要分区保留。准备阶段不会调用模型，点击开始或切换到运行中才执行。

## 配置、权限与历史

配置优先级为角色默认 → 成员通道偏好 → 任务配置 → 本次请求配置 → 步骤配置。

Skill 的增减按上述顺序处理，同一层排除优先，使用稳定版本 ID 去重。功能集合可以完全覆盖为空。每次执行保存解析来源、实际模型、驱动版本、Skill 完整快照、功能实现版本与当时权限。

选用功能不会自动获得权限。执行前检查兼容性，调用时再次检查冻结授权与当前授权。导入 Skill 仍不安装可执行插件、不执行包中脚本、不自动扩大权限。

重试保留已保存的工具回合和功能回执，避免重复执行；角色语义变更仍需新一轮。已生效外部操作和结果未知的操作不能直接随分支重跑。旧请求、旧成果、历史版本不被新配置改写。

## 自由步骤与调度

自然语言安排继续使用明确的有限语法。自定义步骤提供更精确的图：

```json
{
  "steps": [
    {"key":"explore","agent_id":"用户角色ID-A","instruction":"列出候选方案"},
    {"key":"support","agent_id":"用户角色ID-B","instruction":"查证支持条件","depends_on":["explore"]},
    {"key":"oppose","agent_id":"用户角色ID-C","instruction":"独立审查失败条件","depends_on":["explore"]},
    {"key":"merge","agent_id":"用户角色ID-D","instruction":"综合指定成果","depends_on":["support","oppose"],"input_step_keys":["explore","support","oppose"]}
  ]
}
```

`depends_on` 控制执行顺序；`input_step_keys` 控制读取成果。未填写后者时默认读取直接依赖；显式 `[]` 表示等待但不读取。读取对象必须位于控制依赖的上游。显式图不自动注入这些成果的全部祖先分析；老的自然语言安排保留已有祖先读取语义。

调度采用依赖就绪队列。A 后的 B、C 并行，E 只等待 B 时，B 完成即可启动 E，不等待 C。旧运行没有明确控制依赖时继续沿用原有层级屏障，避免更改历史授权语义。循环、重复标识、未知依赖、越界输入在启动前拒绝。

动态委派继续受任务启动时与当前的成员范围共同约束，并保存计划修订记录。模型正文中的 @ 不直接触发运行。

## 独立能力与真实执行

`backend/workbench/capabilities/` 管理选择、实现、版本、授权、调用账本和回执。处理过程为：

1. 在短事务中检查授权、预算与冻结实现，保存操作 ID。
2. 释放事务后执行 Provider，传递稳定操作 ID 供实现核对或幂等使用。
3. 在租约检查通过后记录结果与事件。过期 Worker 不能发布结果。
4. 保存结果可在恢复时重放；非安全操作的中断结果记录为未知，不自动重发。

计算和检查不是 Python eval，也不提供 shell 权限。规则推演接受用户提供的有界整数状态、动作变化、前置条件、边界和目标，由程序执行动作并返回轨迹。非法动作不改变状态；该结果只描述给定规则。

超过 16,000 字符的功能结果外置到内容寻址文件，模型收到预览、哈希和本步骤可回读来源 ID。原文不被摘要替代。访问检查覆盖运行 ID、步骤 ID 和内容哈希。

## 运行时与功能扩展接口

- `framework/registry.py`：显式、带版本的注册表，拒绝重复注册，不从 Skill 上传内容加载 Python。
- `channels/adapters.py`：`ModelTransport`，负责不同模型协议；已有适配器可被新供应商配置复用。
- `framework/drivers.py`：`RuntimeDriver`，负责模型或完整 Agent 的局部执行；核心调度不按供应商品牌判断。
- `framework/contracts.py`：能力、执行器、环境和评价器的公共边界。
- `framework/extensions.py`：API 与 Worker 使用同一管理员配置加载扩展包。

查询 `GET /api/runtime-adapters` 获得已安装适配器、版本和配置 schema。模型通道保存 `adapter_id`、`adapter_version`、`adapter_options`；高级字段由 schema 生成。供应商标识已开放为字符串，新增兼容厂商不再修改后端或前端厂商枚举。

管理员可以在 `.env` 中显式设置：

```dotenv
WORKBENCH_EXTENSION_MODULES=["my_workbench_extension"]
```

该 Python 包提供无参数 `register()`，调用公共注册函数。扩展包是受信任后端代码，需要安装在 API 与 Worker 的环境中并重启；这与普通用户导入 Skill 是两条路径。初始化失败应明确报告，不能悄悄使用另一实现。

注册功能的最小例子：

```python
from pydantic import Field
from workbench.common import StrictModel
from workbench.capabilities.registry import register as register_capability
from workbench.framework.contracts import CapabilityProvider

class Args(StrictModel):
    value: int = Field(ge=0, le=1000)

async def double(args, context):
    # context includes operation_id, run_id and step_id, never a shared DB Session.
    return {"result": args.value * 2}

def register():
    register_capability(CapabilityProvider(
        id="double", version="1", name="翻倍计算", description="计算整数的两倍",
        category="计算", arguments=Args, invoke=double,
    ))
```

注册后无需建立任何专用角色；用户自行授权和选用。实现可以声明输出 schema、副作用、超时、所需运行能力与可否安全重试。外部实现必须自行落实其超时、幂等核对和数据边界，不能将网络写操作标记为纯计算。

模型传输实现接收连接配置、后端解密的凭据、消息、工具和观察回调，返回 `channels.transport.Completion`。完整执行器通过 `RuntimeDriver` 注册工厂及配置冻结函数，`complete(request)` 返回 `runtime.providers.ModelResult`，包含正文、用量、工具回合和公开事件。

完整执行器需声明是否能应用指令、SOP、所选 Skill、独立上下文及平台工具。必要控制未确认时不能假装配置已经生效；新外部执行器必须通过这些契约测试后再给用户使用。取消未确认和费用未知不得填成已取消或零费用。

同功能可以注册不同版本/实现，目录中切换后影响新执行。旧执行继续引用已固定版本；移除旧实现后不承诺历史运行可重跑，但已有回执与历史记录仍可读。

DeepSeek 等以后新增的模型服务，可根据届时实际接口选择已有协议或新增适配器。OpenClaw 等完整 Agent 的接入需要核对其真实接口再实现驱动。本版本没有连接或验证这些外部服务，也没有预装伪实现。

## 记忆、评估与诊断

任务记忆新增 `PATCH /api/conversations/{id}/memory`，接受 `upserts` 和 `delete_ids`，继续检查预期版本、有效期、来源、分支和取代关系。未修改条目保留原元数据，取代关系不能成环。自动要求原文仍由独立账本保留。

七天未唤醒清理派生记忆和索引的原有规则保留，不弹恢复提示，不删除原始聊天和交付物。

`POST /api/evaluations` 使用冻结案例对照已有输出，支持 train/validation/test 标签、必须/禁止文本和已有 JSON/数值检查。所有候选使用相同案例，记录每个案例及整体结果，不自动发布指令或调整权限。没有用这套规则分数冒充事实正确率。

`GET /api/issue-runs/{id}/diagnosis` 返回有失败记录的步骤、尝试证据和阻塞关系，仅用于排查，不断言唯一根因，也不自动重跑。

## 接口清单

| 接口 | 用途 |
| --- | --- |
| GET /api/capabilities | 目录、schema、版本、实现与状态 |
| PATCH /api/capabilities/{id} | 带版本检查的启停或实现切换 |
| GET /api/capability-operations?run_id=... | 真实功能调用记录 |
| GET /api/runtime-adapters | 已安装模型适配器与执行驱动 |
| POST /api/conversations/{id}/plan | 预览自然安排或显式图 |
| POST /api/conversations/{id}/messages | 提交本次配置与步骤覆盖 |
| PATCH /api/conversations/{id}/memory | 条目增量 |
| POST /api/evaluations | 保存同案例离线比较 |
| GET /api/evaluations/{id} | 回读固定规则与输出 |
| GET /api/issue-runs/{id}/diagnosis | 带证据的排查候选 |

## 升级与运行

停止旧服务后更新源码和构建产物，保留原 `data/`、`.env` 和密钥文件。先保留现有数据备份，再按原启动方式运行；Alembic 自动增加新表，旧角色、Skill、会话和成果不重写。新增迁移 `fe120a011000` 已对 v0.10.0 的旧数据路径验证。

有新 Python 依赖时运行 `py -3.12 scripts/manage.py setup`，再用 `start-workbench.cmd`。本源码包包含已构建前端；本次没有操作用户电脑上正在运行的服务。

开发验证：`python -m pytest -q`、`python -m ruff check backend scripts`、`npm --prefix frontend run build`。`python scripts/test_browser.py` 会在同一环境启动隔离测试服务、Worker 和假模型后运行 Playwright，不调用真实付费模型；可设置 `WORKBENCH_BROWSER_EXECUTABLE` 使用已有浏览器。

## 当前边界

本轮实现通用配置、授权、注册、执行和验证链路，并保留已有可靠运行能力。联网搜索/网页采集服务、任意代码沙箱、真实外部 Agent 会话连接、语义压缩、自动 GEPA 搜索和可合并环境分叉仍需按各自契约逐项实现与验证。它们没有被绑定到专用角色，也没有被界面宣称为已可用。
