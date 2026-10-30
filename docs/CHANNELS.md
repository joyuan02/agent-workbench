# 模型连接通道

v0.2 增加可在网页管理的多模型通道。当前接入对象是模型 API；Codex、Qwen Code 等拥有工具和会话的完整智能体运行时仍需独立执行器。

## 使用步骤

1. 打开工作台的“运行时 → 模型 API”，点击“添加运行时”。
2. 选择 OpenAI · GPT、阿里云百炼 · Qwen 或自定义兼容服务。
3. 填写通道名称、API 基础地址、账号可用的默认模型 ID 和 API Key。
4. 保存后点击“测试连接”。测试会发送一次短文本请求，可能产生模型费用；成功表示该通道当时能返回完整文本，不代表其他模型或工具功能已经验证。
5. 在智能体创建或编辑角色，选择这个通道并发布。角色可覆盖模型名称、输出 Token 上限和 Temperature。
6. 在任务编辑中选择已发布的角色版本，再创建运行。已有任务不会自动替换它固定的角色版本。

例如让策略生成专家绑定 Qwen 通道、反驳专家绑定 GPT 通道。在独立分析流程中分别调用两边的服务，双方仅看到允许读取的输入；综合阶段再接收指定成果。

## 服务配置

| 服务 | 协议建议 | 地址 |
| --- | --- | --- |
| OpenAI | Responses API | https://api.openai.com/v1 |
| 阿里云百炼 Qwen | Chat Completions | 按控制台中的地域和业务空间填写 |
| 本机 vLLM / 兼容服务 | Chat Completions | 例如 http://127.0.0.1:8003/v1；请使用与工作台不同的端口 |

界面中的 Qwen 默认地址为北京公共接入地址。业务空间专属域名、其他地域的地址和 Key 需以百炼控制台为准。使用标准模型 API 凭据；不要把交互工具专用的套餐地址当成通用后端服务地址。

基础地址不包含 /responses 或 /chat/completions，平台按协议补齐。远程服务要求 HTTPS，本机回环地址允许 HTTP。本机模型连接不继承环境代理；远程服务仍遵循 HTTPX 的标准代理环境变量。不会自动跟随重定向发送凭据。

Responses 通道使用无服务端会话的请求，并设置 store=false。角色历史与输入仍由工作台管理。当前仅解析文本输出，不自动继承 ChatGPT 的对话、记忆、工具或订阅登录。

## 请求参数

- Responses 使用 max_output_tokens；Chat Completions 可选择 max_tokens 或 max_completion_tokens。
- 某些推理模型不接受 temperature，可关闭发送。
- Qwen 预设关闭 enable_thinking。只有明确支持该参数的 Chat Completions 服务才应发送；非流式调用是否支持思考模式取决于模型。
- 不会在模型报错时静默切换供应商、模型或计费方式。
- 被截断、受过滤或要求工具调用的响应不会被发布为完整文本成果。

## 凭据与版本

API Key 在后端使用 Fernet 认证加密，数据库保存密文。前端只收到是否已有凭据，不收到密钥或密文；Key 不进入角色配置、请求审计或启动快照。供应商错误正文不会回传。

首次保存密钥时自动生成 data/secrets/channel.key。备份工作区时，数据库、成果和这个密钥文件需要配套保管。丢失密钥不能恢复已有密文。也可设置 WORKBENCH_CREDENTIAL_KEY 为 Fernet 密钥；API 与 Worker 必须使用相同配置。源码包排除 data、.env 与运行日志。

编辑通道产生不可变新版本。任务启动固定默认模型、端点、参数和凭据版本；更换密钥默认只影响新运行。需要立即阻止后续调用时停用通道；已发送的请求可能仍会完成。恢复运行不应被当作切换到新凭据的方式。

修改基础地址需要重新输入 API Key，明确确认新的发送目标。更新使用 revision 乐观锁，避免并发编辑相互覆盖。启动预览后的通道更新会使旧预览失效。

## 兼容与验证边界

原有 WORKBENCH_MODEL_* 环境变量通道继续支持，适用于历史角色；新通道无需重启即可被 API 与 Worker 读取。

自动化覆盖两个协议、真实本机 HTTP、凭据加密、错误脱敏、版本固定、通道停用以及混合模型的并行与上下文隔离。尚未使用用户 GPT 或百炼账户调用真实云服务，需要填写凭据后实测。

## 官方资料

- OpenAI Responses：https://developers.openai.com/api/reference/resources/responses/methods/create
- 百炼基础地址：https://help.aliyun.com/zh/model-studio/base-url
- Qwen 兼容接口：https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions/
