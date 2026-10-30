# 独立代码执行服务

2026-10-30：本机现已部署并实测独立 `MAC-Engineering` WSL2 环境，包括正向命名空间、cgroup 资源触发、取消和真实 Codex CLI 内层隔离。受管密钥、本机配置步骤和当前文件边界以 [第三、四批说明](USABILITY_RETRIEVAL_ENGINEERING_20261030.md) 为准。下文手写 profile 示例适用于自行部署；本机使用独立加密密钥和短期代理令牌。

平台 API 和 Worker 不直接执行用户代码。`backend/workbench/sandbox_gateway` 是单独部署的环境服务，协议为 `workbench-sandbox/1`。它属于工程执行设施，模型通道仍是独立配置。

## 主机要求

- Linux 或配置适当的 WSL2；可用的 bubblewrap、用户/挂载/PID/网络命名空间。
- 已由主机管理员委派的 cgroup v2 子树，启用 cpu、memory、pids 控制器，当前用户可以创建子组和设置限额。
- `/usr/bin/python3`，以及需要的解释器/工具。额外只读运行时可配置在 `runtime_roots`；只放执行器所需目录，不挂载平台数据、密钥或个人主目录。
- 运行账号使用独立目录和专用访问令牌。服务默认绑定 `127.0.0.1:8091`；远端通过受控 HTTPS 暴露，不直接公开未保护的 HTTP。

启动会实际运行基础命名空间命令并检查委派资源；任一条件不足，`isolation_ready=false`，拒绝创建和执行，不回退宿主 Shell。成功探测不代替自己的应用依赖、Codex 鉴权和真实任务验证。

## 配置示例

先在主机准备委派资源和工具，再设置环境变量。以下值为结构示例，须替换为自己的路径和专用凭据；不要将实际凭据提交到源码。

```bash
export WORKBENCH_SANDBOX_ROOT=/var/lib/workbench-executor
export WORKBENCH_SANDBOX_TOKEN='<至少24字符的服务专用令牌>'
export WORKBENCH_SANDBOX_CGROUP_ROOT='/sys/fs/cgroup/<已委派子树>'
export WORKBENCH_SANDBOX_MEMORY_MB=2048
export WORKBENCH_SANDBOX_PIDS=128
export WORKBENCH_SANDBOX_MAX_PARALLEL=2
export WORKBENCH_SANDBOX_TTL_SECONDS=7200
python -m workbench.sandbox_gateway.main
```

默认普通命令没有网络。如果需要下载依赖或调用远端模型，在服务端配置命名 profile，再在任务选择该配置名。`allow_network=true` 授予该环境宿主网络通路，应只为确有需要的配置打开。

```json
{
  "offline-tests": {"kind":"command","allow_network":false},
  "codex": {
    "kind":"codex-cli",
    "executable":"/opt/codex/bin/codex",
    "allow_network":true,
    "env":{"OPENAI_API_KEY":"<执行器专用凭据>"}
  }
}
```

将该 JSON 通过 `WORKBENCH_SANDBOX_PROFILES` 传入。若执行器在 `/opt/codex`，同时配置 `WORKBENCH_SANDBOX_RUNTIME_ROOTS='["/opt/codex"]'`。服务不会从平台业务数据库复制模型密钥。

在平台“运行时 → 执行环境”创建连接，服务选择隔离执行服务，填基础地址和服务令牌。“检查环境”只检查健康协议与基础隔离，不消耗模型调用。

## 两种用法

**模型驱动工程工具**：角色选模型 API，按需选择并获准 `workspace.read/write/run/collect/import/diff`；任务选择连接和命令 profile。模型可以修改、执行测试、查看真实回执，再正式导出文件。

**完整 Codex**：角色连接选择完整 Codex 驱动，配置服务端 profile 名和模型名，清空平台已启用功能；任务选择环境。驱动通过 CLI `exec --json --ephemeral --ignore-user-config --sandbox workspace-write --skip-git-repo-check -` 发送任务，保留 Codex 自己的执行边界；模型名经 `--model` 传递。所选角色、SOP、Skill 和明确工程输入都会发送。

完整驱动不等于 ChatGPT 网页登录，也不复用个人浏览器、其他任务会话或全局 HOME。真实 Codex CLI 需在该环境内独立验证版本、鉴权和嵌套隔离兼容性。外层平台不宣称能限制不可观察的内部模型费用。

## 文件和结果

每个运行/步骤使用独立会话 ID。宿主输入只读挂载到命名空间，命令在 64 MiB 工作区和 64 MiB 临时目录运行；cgroup 另限总内存、CPU 和进程数。运行结果由监督器以有界数据导出，验证路径、大小与哈希后应用。

单文件最多 1 MiB，命令导出最多 500 文件/8 MiB；包安装目录 `.venv`、`node_modules`、`.git` 和 `__pycache__` 不作为代码成果导出。超限导出不会提交部分改动。依赖环境需按锁文件重新准备，不将“文件与回执恢复”描述为完整进程或内存快照。

覆盖已有文件需要预期哈希。多来源导入遇到内容冲突整批返回 `conflicted`；模型或用户读取双方后明确处理，不自动覆盖。用 `workspace.diff` 查看指定路径相对选定成果的文本差异，二进制只显示哈希变化；再用 `workspace.collect` 导出正式文件。

`workspace.run` 可提交 `junit_xml_path`，解释实际命令生成的有界 JUnit XML。回执包含测试总数、失败、错误、跳过和执行数；零执行不会显示通过。命令结果与工程哈希绑定，后续修改不能拿旧回执证明新版通过。JUnit 报告本身也不是针对所有业务要求的证明。

客户端中断会请求远端终止进程组，并保存确认或未知状态。服务通过 cgroup 清理后代进程。结果未知时先核对保存回执；支持的工程命令可在调用记录点击“核对远端回执”，再人工重试模型续接，不能盲目重复写操作。

## 早期验证边界（历史）

早期开发环境禁止所需命名空间操作且未提供委派 cgroup，当时实际探测拒绝执行，仅完成协议模拟。2026-10-30 新建的独立 WSL 环境已通过正向执行和真实 CLI 编码测试；模型响应使用本机模拟，未使用真实付费密钥，真实账号与模型能力仍未验证。

参考：<https://developers.openai.com/codex/noninteractive>、<https://developers.openai.com/codex/cli/reference>。所用 CLI 参数已与本次可用 CLI 帮助和官方说明核对。
