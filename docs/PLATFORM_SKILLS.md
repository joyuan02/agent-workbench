# 平台规划与指南实施记录

## 已确认的基线

- 原项目 v0.12.0，backend/workbench 与 frontend/src 为实际源码；未发现适用 AGENTS.md。
- 实际导入 planning-with-files v3.25.2，33 文件，来源 OthmanAdi/planning-with-files，固定提交 dcdfb278de53fdb69b2067ea173dbb1de45345a3。
- 上游以 task_plan.md、findings.md、progress.md 保存工作记忆，按任务选目录；hooks、Shell 和本机会话恢复依赖宿主，导入并不会让平台获得这些工具。
- 新包作为独立不可变版本导入，保留上游旧包与角色绑定；不自动绑定、不授予功能权限。

## 验收计划

1. 规划能力与两个独立 Skill：限定当前运行和步骤、修订冲突与幂等；隔离数据库测试通过后进入阶段2。
2. 复用能力目录、权限交集与诊断授权实现说明、可用性和任务状态；权限/撤销/隔离测试通过后进入阶段3。
3. 后端生成并重验结构化目标，前端使用白名单导航；测试、类型检查、构建和相关浏览器流程通过后交付。

规划笔记只记载工作过程；真实运行状态来自 IssueRun/RunStep，验收依赖测试与人工审查。

## 阶段1验收

2026-10-25：新增规划测试3项、包导入测试1项通过；既有framework/execution_boundaries/task_stages/permissions共41项通过。覆盖修订冲突、幂等、运行和步骤隔离、长正文分页回读、导入前在线备份以及旧角色/绑定/密钥保留。两个 Skill 均通过平台包解析，显式安装不自动绑定。进入阶段2。

补充真实并行集成测试：同一角色在同一运行内的两个并行步骤分别写入、回读自己的规划，确认上下文与原文来源不含同伴笔记；测试通过。

## 阶段2验收

2026-10-25：指南4项、状态2项测试通过；规划与安装回归共5项通过。功能说明复用现有能力目录，实时前置条件区分安装、开关、选择、授权、资源、运行时；未知工具支持返回null，不进行网络探测或解密凭据。跨任务状态复用诊断summary与读取额度，默认只查询当前运行和当前步骤。进入阶段3。

## 接口与使用

所有能力独立注册，适用于任意用户自建智能体。用户在智能体编辑页勾选对应功能即完成启用，无需再到管理权限中授权；两个Skill仅提供方法，不会自动绑定、授权或选择运行时。

| 能力ID | 模型工具 | 参数与用途 |
| --- | --- | --- |
| task_planning | cap_task_planning | action=read；或action=write、expected_revision、完整documents三个Markdown键；每文档最多12000字符 |
| platform_guide | cap_platform_guide | 可选capability_id；功能说明和当前步骤可用性 |
| task_status | cap_task_status | 无参数查当前步骤；case_id查本次关联的诊断summary，保留授权与额度 |
| platform_navigate | cap_platform_navigate | destination为page、task或configuration；无URL，无启动或写配置动作 |

规划记录复用CapabilityOperation保存不可变参数和修订回执，不增加表、不迁移数据库。读写都限定run_id+step_id，冲突需重读，已提交操作可幂等恢复；新运行、新步骤不自动继承旧笔记。较大结果通过现有workbench_read_context分页读取，不能把preview视为完整记录。

导航卡片仅由已应用的platform_navigate操作提供：GET /api/capability-operations?run_id=…的顶层navigation_cards；点击GET /api/capability-operations/{id}/navigation/destination重新校验冻结与当前权限、开关、诊断范围与目标归属。正文、其他能力结果和任意URL不会转换为卡片。导航仅打开既有位置；阶段控制、确认和配置写入沿用原接口。

page标识覆盖工作区、私聊、智能体、Skills、模型API、执行记录及设置各分区。task无case_id仅当前步骤；有case_id要求本次有效summary授权，步骤须在目标运行及授权范围。configuration支持当前智能体权限或指定能力配置，权限目标由后端确定为当前actor。

实际导入前在线备份：data/backups/platform-skills-before-import-20261025T035759560316Z-fb00624221b04ebdabad049072b2f4e0.sqlite3。导入后只读对比确认agents、agent_versions、agent_policies、channels、channel_versions及旧skill_versions/skill_files与备份一致，仅新增两个Skill版本。

## 阶段3与最终验证

2026-10-25：三个阶段共21项新增后端测试通过（规划4、包导入1、指南4、状态2、导航10）；导航覆盖有效页面/当前步骤/获授权任务/配置项、未知目标与额外字段、授权撤回和过期、目标删除、步骤归属、全局停用、伪造回执和损坏参数。独立审查未发现明确的授权或上下文隔离漏洞。

完整Playwright套件59项通过，含3项新导航交互；专项3项再次通过。截图验证1440px桌面及390px手机布局。TypeScript类型检查和Vite生产构建通过；Ruff lint全量通过，本次16个Python文件格式检查通过。构建仍提示约618kB主JS包超过500kB建议阈值。

全量后端为328通过、3失败：test_sandbox_resources中的Linux gateway/bubblewrap要求及Windows符号链接权限限制，未降低既有隔离边界来适配本机。全量Ruff format仍有15个本次未修改的既有文件不符合格式；保留原状，未进行无关格式改写。Starlette TestClient仍有现有httpx弃用提示。这些限制不影响上述新增验收。

确认真实数据库无排队/运行中的任务后，以原manage.py停止并重新启动本项目API与Worker；服务健康、Worker在线、真实/api/capabilities已加载task_planning/platform_guide/task_status/platform_navigate。未自动执行任何业务任务或修改角色授权/绑定。
