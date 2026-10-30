# MAC 多格式附件实现与验收记录

日期：2026-10-27（北京时间）。对应 ATTACHMENT_IMPLEMENTATION_PLAN_20261027.md。

2026-10-28 补充：Docker Desktop 和受限 DOC 镜像已就绪，方案已正式启用，8 种格式的真实线上流程通过；见 [正式发布记录](ATTACHMENT_RELEASE_20261028.md)及 [DOC Docker 验收记录](ATTACHMENT_DOCKER_20261028.md)。下文“本机无 Docker、未发布”等内容是 10 月 27 日的历史状态。

本次实现新增附件底座、格式解析、冻结上下文与前端操作，使用隔离数据验证；正式数据库仍为原版本，正式 API/Worker 和 frontend/dist 尚未切换。不要把下面的代码与隔离验收结果解释为已经在线生效。

## 功能与接入

- 二进制原件采用独立 BlobStore/CAS，原件版本、派生表示和解析作业分别持久化；旧 Material/text ArtifactStore 保留。
- 上传采用 multipart、有界请求体计数和落盘；原件下载逐字节一致，静态解析异步执行且不启动业务角色。
- 持久解析队列包含租约/fencing、有限重试、取消、超时和进程清理；迟到结果不能替换新作业或旧执行输入。Windows 解析启动器先暂停，附加已查询验证的 Job Object 后再恢复，进程树总提交内存硬限 4 GiB、最多 8 个进程，关闭时终止整树，失败不静默回退。
- TaskRequest.attachment_refs 固定原件/表示 UUID、hash、selector 和是否请求视觉输入；准备阶段、正式执行与重试均保留该快照。pending 草稿不会自动绑定后来结果。
- 私聊仅凭附件 ID 不能读取其他会话资料；逐步骤 reference_ids 继续过滤。范围回读使用冻结来源、分页游标及精确定位。
- ContextManifest v2 同时记录范围载入、回读、解析覆盖与版本。pagination_complete/旧 complete 是分页语义，parser_complete 是机器解析覆盖，两者都不证明语义正确或模型已经读懂。
- 新 native-media/3 支持 Chat Completions/Responses 图像输入，旧 native-text/2 保留。图像字节只在发送边界解析和校验，不进入持久请求正文；视觉 token 保持未知，不用 base64 字节冒充 token。供应商私有续接保持原样。
- 模型视觉能力为支持/不支持/未知三态，需明确支持及相应适配器；不猜现有模型能力、不自动换模型或额外付费重试。
- 工程输入使用 inputs/attachments/attachment/version/representation 命名空间；选择局部范围不传整份原件，当前 gateway 的单文件 1 MiB 限制继续生效，超限明确拒绝。
- 前端支持多选、拖放、图片粘贴、上传进度与取消、状态和目录、分页预览、范围选择、原件下载、冻结来源卡片；未就绪不自动发送。草稿仅在浏览器当前会话内保存，刷新前有明确提示。

## 各格式的实际状态

| 类型 | 已实现并验收 | 明确边界 |
| --- | --- | --- |
| TXT/MD/代码/JSON/CSV 等 | 严格编码读取、原文及行号 | 不执行文件代码；正文及节点预算明确限制 |
| PNG/JPG 等 | 安全预览、方向处理、RapidOCR CPU | 多帧仅首帧；自然画面理解需要实际视觉模型 |
| PDF | Docling CPU 布局、表格、区域 OCR、全部内容层、页/图资产及全部 provenance | 固定 PyPdfium 后端；机器解析需要复核，最多 200 页 |
| DOCX | 段落、表格、图片、页眉页脚、逻辑定位 | 不伪造 Word 页码，修订/隐藏/批注等读取范围通过警告呈现 |
| XLSX | 单元格、公式/缓存、格式/合并、图片 | 不重算公式，不取外链，图表视觉解释未自动执行 |
| PPTX | 文字、shape、表格、图表数据、备注、图片 | 原生对象与内嵌图预览，不等同整页渲染或媒体执行 |
| ZIP | 安全目录、显式选择成员后读取及内部路径引用 | 不自动递归嵌套包；加密、不安全路径、重复冲突或资源异常明确拒绝 |
| DOC | 固定 digest 的本机受限 LibreOffice 容器适配器已实现 | 本机无 Docker/可用 WSL，尚未真实启用或验收转换；原件可保留下载 |

MinerU 为后续可选增强，保留已克隆固定源码；本轮未安装大型增强服务或其权重。

## 解析环境与复现

独立解析环境位于 D:\多智能体\.runtime-inspection\attachment-parser-20261027，不向业务 .venv 安装文档解析依赖。

- Windows x64 / Python 3.12.3；CPU torch 2.7.1+cpu、torchvision 0.22.1+cpu。
- Docling-slim 2.142.1、RapidOCR 3.10.0、ONNX Runtime 1.31.1。
- docs/attachment-parser/requirements-win-py312.lock 锁定 89 个平台 wheel 及 SHA256。
- docs/attachment-parser/models.lock.json 锁定 5 类用途、10 个模型支持文件、来源 revision 及许可。
- 缺失/损坏模型明确失败；上传作业不安装依赖或下载模型。运行 CLI 使用任务私有 home/cache/token 路径和 Python 网络守卫。
- Docling-parse 在中文安装路径读取 glyph 原生资源失败，已复现并固定改用支持的 PyPdfiumDocumentBackend；保留完整 Docling 布局、TableFormer 和 OCR 管线。另修复最小进程环境下 Path.home 不可确定及默认迭代漏掉页眉等内容层的问题。
- 图片预览每份至多 10 MiB；需要 JPEG 编码或缩小时保存尺寸/scale_x/scale_y。OCR 使用规范化原尺度位图，原件不改写。
- 透明 RGBA/LA/调色板 PNG 合成白底后供预览及 OCR，记录归一化处理，避免透明黑底和黑色内容同色；原件仍保留 alpha。

运行说明见 docs/attachment-parser/README.md。非敏感运行配置草案在 .runtime/attachment-runtime.proposed.env，尚未写入正式配置。发布时应同时应用配置、备份、迁移、构建和切换 API/Worker；新执行协议为 3，旧 worker-v2 在线时会阻止新执行。

## 验收记录

- 最终全后端回归：446 passed、7 skipped、外部网络尝试 0，包含 Windows 硬限额及最终安全错误提示，记录 .runtime/attachment-backend-release-check.log/XML。
- 其中六个跳过是业务 .venv 未安装解析依赖；对应真实解析测试在独立环境 13/13 通过。另一个是 Windows 账户没有创建 symlink 的权限，不计为通过。
- 前端：TypeScript、32 项 Node、36 项隔离浏览器及 staged 构建通过。浏览器包含真实 API/Worker 文本上传到冻结消息的完整链路。
- 真实 CLI：图片、DOCX、XLSX、PPTX、ZIP；数字 PDF 两页标记与两张表保留，扫描 PDF OCR 测试标记正确，PDF 联网尝试为 0。
- 真实后端管线：8 份自有样本经上传、真实解析进程、原件下载字节校验、派生资产 hash 校验和冻结上下文，均 ready；业务模型运行数 0。加入硬内存限制后完整重验，8 份仍全部 ready，每份均核实 Job Object 4 GiB/8进程/KILL_ON_JOB_CLOSE 和零联网尝试。记录 .runtime/attachment-full-pipeline-joblimits-20261027/pipeline.json 与 process-constraints.json。
- 数据库：只读备份当前正式 SQLite，在副本上升级 0014→0015，历史各表行数保留、foreign_key_check=0，没有启动副本业务 Worker。脚本 scripts/attachments_check_migration.py。
- 专项验证覆盖旧材料兼容、私聊隔离、范围/hash 越界、解析版本冻结、取消/超时/关闭、两类媒体协议工具续接、媒体大请求预检、工程输入版本冲突和逐步骤视觉能力过滤。

完整前端记录见 .runtime/attachment-frontend-validation-20261027/FRONTEND_VALIDATION.md；解析记录见独立目录 verification-native 与 verification-pdf-complete。静态检查使用项目 Ruff；全仓检查发现的导入/格式项已统一，属于格式变更，不改变原业务逻辑。

最终 Ruff check 和 format --check 均通过（313 个 Python 文件）；源码核对清单位于 .runtime/attachment-source-manifest-20261027.json。桌面附件面板、桌面范围预览与 390px 手机弹窗截图已实际查看，无明显遮挡或横向溢出，截图保存在前端验收目录。

## 发布与尚需条件

本次没有使用付费模型、修改正式数据库、重启正式服务或替换正式 dist。视觉输入已验证协议和续接，需要实际模型通道能力确认后才可使用；未声称已做真实模型语义质量验收。

DOC 转换须先有本机 Linux Docker 引擎和固定镜像，并通过宏/外链/损坏文件/超时等验收。deploy/attachment-doc 已准备 Dockerfile、UNO 转换程序和运行约束；运行时不拉镜像、固定本机 daemon/空客户端配置、不挂宿主输出目录、禁网/非 root/只读/cap drop、计数回传转换字节。

普通解析子进程隔离崩溃和运行流程，不等同于文件系统安全沙箱；Python 网络守卫也不是内核防火墙。DOC 不会在宿主裸调用 Office。原件、版本及权限规则仍由 MAC 校验。

协议参考：[OpenAI 官方图像输入协议](https://developers.openai.com/api/docs/guides/images-vision)。
