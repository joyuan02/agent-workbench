# 多格式附件：GitHub 与研究方法调研

检索日期：2026-10-27（北京时间）。面向 MAC 私聊与任务的图片、PDF、DOC/DOCX、XLSX、PPTX、ZIP 阅读方案。

本轮只检索公开一手来源和形成方案，没有安装依赖、下载模型、上传用户附件、修改应用代码或调用真实模型。以下“推荐”是基于当前公开接口和 MAC 架构的工程判断，尚非本机性能、成本或质量实验结论。

## 建议采用的组合

MAC 自己保留原件、解析版本、授权、读取范围、来源定位和运行快照。解析引擎通过适配器接入，统一返回结构化文档、文本、表格、页面/区域图片及覆盖报告。

优先验证 Docling 的统一文档结构与转换接口、RapidOCR 的本机 OCR 基线；用 MinerU 与 PaddleOCR 作为复杂扫描/版面/公式/表格的候选对照。MarkItDown 可作轻量转换与兼容对照。原生 Office 对象读取继续保留，避免只存 Markdown 或把 XLSX 全部截图后失去公式、数据类型与单元格定位。

## 主要 GitHub 候选

### Docling

- 官方格式页包括 PDF、DOCX/XLSX/PPTX、图片，当前也列出需要 LibreOffice 的旧 DOC/XLS/PPT。
- `DoclingDocument` 保留正文树、表格、图片、可用的布局坐标和 provenance，适合作为 MAC 内部统一结构的参考。
- HybridChunker 按文档结构和 token 预算切分；长表可保留重复表头。适合分页回读，但切块结果不能代替原件或成为“已读全文”的证明。
- 代码 MIT；模型与依赖单独核对。CPU/Windows 可运行不代表所有附加模型在本机均能低延迟执行。

来源：[仓库](https://github.com/docling-project/docling)、[输入格式](https://docling-project.github.io/docling/usage/supported_formats/)、[统一文档结构](https://docling-project.github.io/docling/concepts/docling_document/)、[切分](https://docling-project.github.io/docling/concepts/chunking/)。

### RapidOCR

- 候选用途：本机 OCR 基线，尤其评估 Windows 与 ONNX Runtime 的集成成本。
- OCR 结果用于文字层，不替代图片场景、图表关系或复杂版面分析。
- 固定引擎、模型文件、语言/字典与内容哈希；代码许可与模型许可分别核对。

来源：[官方仓库](https://github.com/RapidAI/RapidOCR)。

### MinerU

- 检索时官方 releases 标记最新为 4.0.12（10 月 11 日），不能继续按早期 2.x 的格式或部署能力做判断。
- 当前主文档列出 PDF、图片、DOC/DOCX、PPT/PPTX、XLS/XLSX 等；具有原生 Office 路径、分层解析与稳定页/块定位。
- 4.0.12 的服务 API 提供异步任务与输入复用；默认临时资源保留时间为 24 小时。MAC 必须把已验证结果持久保存到自己的版本存储，不能把解析服务的临时 URL 当历史原件。
- 当前为 MinerU Open Source License：基于 Apache 2.0 加附加条件，并非纯 Apache 2.0；有面向第三方在线服务的标识要求等。具体权重及依赖仍需分别核对。

来源：[仓库](https://github.com/opendatalab/MinerU)、[当前 release](https://github.com/opendatalab/MinerU/releases)、[实际许可文本](https://github.com/opendatalab/MinerU/blob/master/LICENSE.md)。

### PaddleOCR / PaddleOCR-VL

- 可作为中文扫描文字、复杂表格、公式和文档图片的重点候选；项目内包含不同推理开销的 OCR 与 VLM 路线。
- 检索时 releases 标记 PaddleOCR 3.7.0；PaddleOCR-VL-1.6 论文发表于 2026-06。选引擎时应固定具体版本与模型，不能将整套项目当单一性能对象。
- 代码 Apache-2.0。VLM、本机 CPU、GPU、ONNX 或独立服务的部署路径应分别验证；不根据参数量或榜单预设当前 Windows 机器的速度。

来源：[仓库](https://github.com/PaddlePaddle/PaddleOCR)、[releases](https://github.com/PaddlePaddle/PaddleOCR/releases)、[VL-1.6 论文](https://arxiv.org/abs/2606.03264)。

### Microsoft MarkItDown

- 适合轻量格式转换和兼容对照，支持 Office、PDF、ZIP 等转换到 Markdown。
- Markdown 适合作为阅读展示，不应成为 MAC 唯一存档：单元格类型、公式、版面坐标和来源版本应独立保留。
- 当前主文档的 `markitdown-ocr` 插件使用 LLM Vision；未提供 `llm_client` 时会跳过 OCR。MAC 应将这种情况转为明确覆盖状态，不显示为“全部读取”。
- 代码 MIT；插件、云端服务和模型调用独立核对与配置，不随上传自动启用。

来源：[官方仓库及插件说明](https://github.com/microsoft/markitdown)。

## 值得吸收的方法

### 1. 先识别全局版面，再读取高分辨率局部

MinerU2.5 将低分辨率全局布局与原分辨率局部识别分开，保留密集文字、表格和公式细节。MAC 可以吸收该思路：先识别页型和元素，再让合适引擎处理具体区域，保留原页、裁剪坐标、阅读顺序及邻近上下文。

这是一种候选处理策略，不等于未经测试就能保证提速或节省 token；也不能只保留裁剪图而丢失其上下文。

来源：[MinerU2.5](https://arxiv.org/abs/2509.22186)、[PaddleOCR coarse-to-fine 研究](https://arxiv.org/abs/2603.24326)。

### 2. 按文档类型选择整页与局部策略

Dolphin-v2 区分电子文档与拍照文档：电子页按元素解析，畸变拍照页采用整页理解。MAC 的路由应将原生电子页、扫描页和手机拍照分开，避免统一重做 OCR 或统一逐块裁剪。

来源：[Dolphin-v2，2026-02](https://arxiv.org/abs/2602.05384)。

### 3. 保留结构化表示、文本与页面视觉三个视图

SmolDocling 的 DocTags 将内容、结构和位置结合。对 MAC 的建议是保留双轨/多视图：原生对象与文字用于精确检索，原页与区域图用于检查图表和版式，模型解释作为单独派生内容保存，不能覆盖原文。

PDF 定位到页/区域；Word 定位到标题/段落/表格；Excel 定位到 sheet/range 并区分公式与缓存结果；PowerPoint 定位到 slide/shape/备注；ZIP 定位到完整内部相对路径。

来源：[SmolDocling](https://arxiv.org/abs/2503.11576)、[DoclingDocument](https://docling-project.github.io/docling/concepts/docling_document/)、[openpyxl 读取语义](https://openpyxl.readthedocs.io/en/stable/tutorial.html)。

### 4. 优先建设难例与保真评测

PaddleOCR-VL-1.6 和 MinerU2.5-Pro 均强调针对难区/难例和标注质量的改进，其中主要是训练与数据方法。MAC 可吸收“分类记录失败并补充难例”的工程思路；这些论文不能直接证明一个运行时的自动重试策略有效，也不意味着第一版需要训练模型。

来源：[PaddleOCR-VL-1.6](https://arxiv.org/abs/2606.03264)、[MinerU2.5-Pro](https://arxiv.org/abs/2604.04771)。

### 5. 视觉检索后置，命中后仍回读证据

ColPali 用页面图像的多向量表示寻找相关页，适合图表和版面主导的检索，但检索命中不是解析正确或答案正确的证明。MAC 第一版可先做结构化目录、全文检索和范围回读，再以可选适配器对照视觉检索，保持步骤授权范围。

当前 `colpali-engine` 官方建议新项目转向 Sentence Transformers 多向量接口；不同 checkpoint 的底座与 adapter 许可并不相同，不能泛称 ColQwen 都是 Apache。

来源：[ColPali 论文](https://arxiv.org/abs/2407.01449)、[官方仓库](https://github.com/illuin-tech/colpali)、[多向量接口](https://www.sbert.net/docs/multi_vector_encoder/usage/usage.html)。

## MAC 的验证方案

先用自有或获许可的 30–50 份小型黄金样本覆盖所有目标格式，加入双栏、跨页表格、合并单元格、中文数字、负数/百分比、页眉页脚、手机拍照、扫描件、密码/损坏文件、ZIP 混合类型及同名文件。

比较三条路径：原生读取；原生＋OCR/视觉补充；按需加入视觉检索。固定原件 hash、解析器/模型版本、配置和题目，不把失败或超时样本排除出分母。

分别报告：

- 文字错误、遗漏与重复，尤其数字和单位。
- 阅读顺序、表格行列/合并关系、公式与脚注保留。
- 引用能否定位，以及来源是否真正支持结论。
- 无答案、证据冲突和缺页时能否正确说明不足。
- 实际页/区域覆盖、按范围回读与权限隔离。
- 冷启动、峰值内存/显存、耗时、磁盘与真实调用费用。
- 重启恢复、缓存版本、取消、ZIP 越界/展开限制与旧材料兼容。

OmniDocBench 的方法覆盖文字、阅读顺序、表格、公式等多维评测。当前仓库版本标记和榜单/数据版本有差异，复现时需要分别锁定提交与数据版本。代码 Apache-2.0 不等于数据可商业使用；官方数据说明限定研究/非商业。其完整评测环境也不应直接装进 MAC 的生产 Python 环境。

来源：[OmniDocBench](https://github.com/opendatalab/OmniDocBench)、[数据许可](https://huggingface.co/datasets/opendatalab/OmniDocBench)、[评测依赖](https://github.com/opendatalab/OmniDocBench/blob/main/pyproject.toml)、[MMLongBench-Doc](https://arxiv.org/abs/2407.01523)、[ALCE](https://github.com/princeton-nlp/ALCE)。

## 对当前方案的调整

1. 先实现 MAC 自有附件原件、不可变解析版本、结构与视觉来源定位、持久状态和冻结授权；解析器只能返回派生结果，无权改变角色权限或发起业务执行。
2. 用统一适配器接入少量候选，优先完成 CPU 可运行基线；高开销模型在独立可选服务验证，避免改动当前生产依赖环境来试装。
3. DOC 优先验证现有转换器支持，不能简单改扩展名；XLSX 的原生数据/公式和 PPTX 的对象/备注保留独立读取路径；ZIP 由 MAC 控制清单、范围、展开预算和来源授权。
4. 所有缓存按原件、解析配置和版本标识；第三方临时资源转存到 MAC 自己的历史存储。物理解析缓存复用不得使其他分支的分析或问答进入独立上下文。
5. 以本机样本的保真和来源正确性选择默认引擎，再决定是否启用更高开销解析。自动摘要、模型微调、全量视觉索引和复杂多 agent 文档问答留到有明确收益证据之后。

本方案不会因为引入某个项目自带的 Skill、MCP 或 Agent 工具就扩大 MAC 权限，也不会让上传文件触发隐式外发、付费模型请求或包内脚本执行。
