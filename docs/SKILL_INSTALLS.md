# 已安装的设计 Skill

- 名称：oil-ui
- 上游：https://github.com/oil-oil/oil-ui
- 元数据版本：0.23.8
- 固定提交：feb1f95e8cec48bb8ba35181cb66f94f23b1b6fc
- 平台导入：39 个文件，包含 SKILL.md、references、assets、scripts 及许可证；未绑定任何智能体。
- 本机来源：D:/多智能体/platform-skills/oil-ui，由 platform-skills 的 Git 子模块记录。

界面设计依据和约束见 UI_DESIGN.md。Skill 内脚本仅保存为包内资源，当前平台文本模型运行时不会自动执行脚本。

## 平台任务规划与指南

`platform_skills/` 保存两个可独立导入的包，不自动绑定任何智能体，也不授予能力或权限：

- `planning-with-files`：平台适配版本 `1.0.0-platform`，通过当前运行当前步骤的 `task_planning` 能力记录 `task_plan.md`、`findings.md`、`progress.md`；笔记不替代真实运行状态、阶段控制或验收证据。
- `platform-guide`：通过平台现有能力目录与权限接口说明功能、查询当前可用性和获授权任务状态，并请求经前后端校验的导航卡片。

规划包以实际已导入的 OthmanAdi/planning-with-files `3.25.2` 为参考，上游固定提交 `dcdfb278de53fdb69b2067ea173dbb1de45345a3`，原 `SKILL.md` SHA-256 为 `da62852b8650028fa7d026dc075e2cc882404989bd6cb310fd5359a4acb48719`。适配是独立包版本，原包、文件与既有绑定保留；不使用 CLI hooks、session-catchup 或宿主扫描。

在项目根目录显式运行：

```powershell
.\.venv\Scripts\python.exe scripts/install_platform_skills.py
.\.venv\Scripts\python.exe scripts/install_platform_skills.py --apply
```

默认仅只读预览。`--apply` 在需要导入时，先用 SQLite online backup 将含已提交 WAL 数据的快照保存到 `data/backups/platform-skills-before-import-<时间>-<随机值>.sqlite3` 并检查完整性，再复用正常的 `import_packages` 事务导入。工具不运行数据库迁移、不修改密钥、角色、权限或 Skill 绑定；同一包哈希的再次导入为幂等操作。`metadata.workbench.requires_capabilities` 仅提示缺少的能力，仍需用户在现有配置入口选择 Skill 并授权所需能力。
