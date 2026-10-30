# DOC Docker 准备与验收记录

日期：2026-10-28，北京时间。项目目录：`D:\多智能体\agent-workbench`。

发布更新：同日已正式启用并通过 8 种格式线上冒烟，见 [正式发布记录](ATTACHMENT_RELEASE_20261028.md)。下文“未发布、配置草案”等描述记录此前准备阶段状态。

本机 DOC 转换环境已构建，未加密 Word 97 DOC 和以 `.doc` 命名的 RTF 内容，其上传、转换、读取、下载及冻结上下文已在隔离环境通过；没有声称 API 接受 `.rtf` 后缀。正式 `.env`、数据库、API/Worker 和前端发布目录未由本轮操作修改。配置仅写入 `.runtime/attachment-runtime.proposed.env` 草案。

## 固定运行环境

| 项目 | 实际值 |
| --- | --- |
| 宿主 | Windows，Docker Desktop 4.97.0 / Engine 29.9.2 |
| 引擎 | 本机 Linux/amd64；显式 `npipe:////./pipe/docker_engine` |
| 基础镜像 | `debian@sha256:62bd423aeee912639ca8ee681c2b762cb3e25137e0a92b20be455898a9f034ad`，Trixie |
| **最终转换镜像** | **`sha256:ecca1f1dc27e33af2992280f46b31a6b180d5ce2831c06ed4e0b118facc30b4f`** |
| LibreOffice writer/core/python3-uno | `4:25.2.3-2+deb13u8` |
| 镜像内转换代码 SHA256 | `f86f032d12846cc457f8637cb41f501b8f00761da046ea87fbfa153698882a55` |
| Docker CLI | `C:/Users/14766/AppData/Local/Programs/DockerDesktop/resources/bin/docker.exe` |

运行时使用最终镜像 ID，不使用可变 tag，不拉取镜像。Bookworm/LibreOffice 7.4 缺少 `DisableActiveContent`，已排除。构建使用正常签名校验的 APT 索引、强哈希下载校验和最终离线安装。镜像内保存 255 个包的版本清单和 177 个下载项的来源/大小/哈希；固定 base 加清单不等同未来 APT 重建字节完全相同。

## 实现与实际验证

- 自动发现 Docker Desktop 每用户安装路径，覆盖旧 Worker PATH 未刷新的情况；也可显式配置本地绝对 CLI 路径。显式无效配置直接失败，不改系统 PATH，不继承远程 Docker context、凭据或 `DOCKER_HOST`。
- 每次转换使用非 root 用户、只读根目录、禁网、全部 capabilities 移除、no-new-privileges、无容器日志、一个原件只读挂载。临时目录限 256 MiB；容器内存及含 swap 的总量均为 768 MiB，CPU 1、进程数 64、单文件 64 MiB、内置硬超时 95 秒；宿主有独立时间和 50 MiB 输出计数限制。
- 转换前回读必需的安全配置；禁止宏执行和外链更新，交互请求一律中止。签名固定选择 Word 97/RTF 导入过滤器，并核对实际过滤器。真实损坏 OLE 曾触发自动纯文本回退，此缺陷已修复并复验。
- 保留原件，转换 DOCX 经 OOXML 校验后作为独立派生资产保存，提供正确 MIME、附件文件名及 hash 校验下载；图片资产的原有限额保持独立。转换保真标为 `not_verified`。
- 嵌套表格、页眉页脚表格（含首页/偶数页变体）目前未完整提取，命中即标为 `partial/complete=false`；脚注、尾注、批注、文本框、公式等转换后未读结构也有覆盖提示，不据转换成功声称完整读懂。

实际样本结果：

| 自制样本/流程 | 结果 |
| --- | --- |
| Word 97 DOC、RTF 命名为 DOC | ready；正文和表格标记保留，原件 hash 不变 |
| RTF 外链字段 | ready；缓存正文保留，未读入测试外链标记 |
| 损坏 OLE DOC | failed，`legacy_doc_conversion_failed` |
| 错误签名 DOC / ODT 伪装 DOC | failed，`legacy_doc_format` |
| 已验证有效密码的加密 DOCX | failed，`archive_invalid`；没有解密正文输出 |
| 平台完整流程：RTF、真实 Word 97 | 上传→真实 JobRunner→受限 CLI→Docker→CAS 下载→冻结引用全部通过 |
| 平台真实 API 取消 | 先观察到本作业转换容器运行，取消后 job=cancelled、无派生表示发布、原件保留，最终容器不存在 |
| Docker 硬超时及强制清理探针 | 超时退出 137，清理后容器不存在；该探针与上一项真实平台取消分别记录 |

平台两份成功解析均核实 Windows Job Object 总内存硬限 4 GiB、最多 8 进程和关闭时终止整树。业务/模型运行相关五类表计数均为 0，解析器及验证主进程外联尝试为 0；未使用私有文件或付费模型。

## 活动内容对照与未覆盖范围

两个自制 ODT 替代探针获得了有效正向对照：允许更新的对照读入外链标记；允许宏且 `Hidden=False` 的对照由 OnLoad 自动写入临时标记。复用部署转换器完整安全配置的受限对照均未出现对应标记，正文保留。

这两个探针仅在测试进程内把 `input_filter` 改为 `writer8` 以加载 ODT；生产适配器拒绝该签名。它们支持整套受限配置的行为结论，不能证明所有真实 DOC/VBA 的行为，也不能把效果单独归因于某一个安全选项。

真实 Word 97 密码夹具尚未验证有效：生成物有密码与无密码均不能打开，因此不计为通过。专项报告有意保留 `baseline_passed=true`、`passed=false`，原因是该加密 DOC 检查不可判定。当前支持承诺限未加密 Word 97/RTF；密码保护文件需要先解密。转换版式和任意客户文件的语义准确率未验证。

健康 daemon 下已验证清理；daemon 故障时删除仍为尽力执行，不能据任务终态保证删除成功，容器内硬超时是独立的限制。本轮未声称完成真实超大 DOC 输出、所有资源耗尽路径或所有宏变体的压测。

## 回归与证据

- 完整后端：462 passed、7 skipped、外联尝试 0。记录 `.runtime/attachment-doc-backend-20261028.log` 与 XML。六项解析依赖跳过由独立环境覆盖，另一个是 Windows symlink 权限。
- 最后新增表格覆盖提示后，独立解析环境定向回归 16/16 通过（原 13 项加 3 项，含页眉页脚各变体子用例），正常表格仍 ready。完整后端数字是该最后提示修复前的一次运行，未把定向回归冒充全量重跑。
- 5 项 DOC 清理/验证脚本测试独立记录；项目 Ruff check 和 format --check 通过。
- 镜像/依赖审查：`D:\多智能体\.runtime-inspection\attachment-doc-final-review-20261028\DOC_FINAL_SECURITY_DEPENDENCY_REVIEW_20261028.md`，同目录包含版本/下载清单、最终镜像源码核对、覆盖提示前后证据和 16 项测试日志。
- 最终专项：`D:\多智能体\.runtime-inspection\attachment-doc-20261028\live-final-v3\verification-doc.json`。前面的 live/v2 等目录是排查历史，不是最终通过报告。
- 最终真实平台流程：`D:\多智能体\.runtime-inspection\attachment-doc-20261028\api-pipeline-final-v2-ccf97e5b53ae4ebdb8043472354efcec\doc-pipeline.json`。
- 本轮源码核对清单：`.runtime/attachment-doc-source-manifest-20261028.json`。

## 发布准备

Docker 环境无需用户继续手工配置，使用时保持 Engine running。配置草案包含独立解析器/模型目录、固定转换镜像和 Docker CLI。尚需作为一次正式附件功能发布执行：备份正式数据，迁移到 0015，应用配置，构建前端，协调切换 API/Worker 并核对执行协议 3，随后做正式环境自制文件冒烟。10 月 27 日的迁移副本及前端 staged 验收仍见原实现报告；本轮没有执行上述发布步骤。

构建与重验方法见 `deploy/attachment-doc/README.md`。过滤器和交互 API 的依据分别为 [LibreOffice XComponentLoader](https://api.libreoffice.org/docs/idl/ref/interfacecom_1_1sun_1_1star_1_1frame_1_1XComponentLoader.html)、[XInteractionAbort](https://api.libreoffice.org/docs/idl/ref/interfacecom_1_1sun_1_1star_1_1task_1_1XInteractionAbort.html)；这些接口说明不替代本地验收。
