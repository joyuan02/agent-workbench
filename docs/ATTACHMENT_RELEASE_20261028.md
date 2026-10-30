# 多格式附件正式发布记录

日期：2026-10-28，北京时间。正式地址：[http://127.0.0.1:8000](http://127.0.0.1:8000)。

当前方案已完成正式配置、数据库迁移、前端切换和 API/Worker 启动。文本、图片、PDF、DOC/DOCX、XLSX、PPTX、ZIP 已通过正式地址的常驻 Worker 验证。操作方法见 [附件使用说明](ATTACHMENTS.md)。

## 切换及数据保留

1. 原数据库为 `0014a20261025`，原 API/Worker 为执行协议 2。没有活跃或排队业务；4 个 pending 步骤均属于已失败父运行，不可调度。
2. 对最新正式库只读备份并在副本演练升级，历史表行数保留、外键异常 0。升级副本与原样备份分别保存。
3. 按项目路径和命令标记核对 Windows venv 父子进程，停止旧 Worker 和 API 整树，确认没有对应服务进程或 8000 监听。
4. 停机后备份原样 SQLite、data、artifacts、密钥、原 `.env`、原 `frontend/dist` 及切换前磁盘源码，共 433 个文件并记录 SHA256。位置：`.runtime/attachment-release-20261028/deployment/backup`，其中配置和凭据属于本地恢复资料。
5. 仅应用六项附件环境配置：独立解析 Python、离线模型目录、并发 1、超时 180 秒、固定 DOC 镜像及本地 Docker CLI。逐键比较确认其他环境配置未变。
6. 正式库升级至 `0015a20261027`，新增五张附件表。启动前核对历史表行数保留、`foreign_key_check=0`、`integrity_check=ok`。
7. 按文件 hash 核对并切换新前端，保留旧目录；启动新 API/Worker。正式健康检查为 `execution_protocol=3`、`attachment_contract=1`、`active_workers=1`、`incompatible_workers=0`。

未处理其他系统服务或 Docker 容器，没有重装业务环境或更改模型连接。

## 正式验收

自制验收私聊：`f6e2e6a5-7b8a-4bd2-9f8a-ca5162aa6a11`，标题“附件发布验收 20261028 dabe4142f0f5”。没有读取其他聊天正文。8 类文件全部 ready：

| 格式 | 核对内容 |
| --- | --- |
| MD | 原文标记、原件 hash、固定引用 |
| PNG | 本机 OCR 标记、预览资产 |
| PDF | 两页文字、表格结构、派生资产 |
| DOCX | 段落、表格、图片资产 |
| XLSX | 单元格、合并结构及内容 |
| PPTX | 幻灯片文字、备注、资产 |
| ZIP | 先 needs_selection，选成员后重试；旧目录表示 hash 保持、新表示可读 |
| DOC | 真实 Word 97，经受限镜像转换；正文、表格、原件和转换 DOCX |

逐份校验原件、全部派生下载 hash 及冻结引用；消息全部 `execute=false`，本验收没有启动业务角色或产生付费模型调用。原有 workflow、issue run、agent run、run step、step attempt 的表计数与停机备份一致，workflow 仍为 15、运行中任务 0。

正式页面另通过真实按钮上传 1 份自制 MD，确认解析可用、预览标记和原件逐字节下载一致；HTML/JS/CSS 实际响应 hash 与发布产物一致。桌面 1440px、手机 390px 及预览弹窗无明显遮挡或横向溢出，4 张截图已复核。页面异常、消息/执行提交、外网请求均为 0。最终只归档上述自建验收私聊，保留全部记录，未删除其他内容。

## 固定版本和证据

- DOC 镜像：`sha256:ecca1f1dc27e33af2992280f46b31a6b180d5ce2831c06ed4e0b118facc30b4f`；LibreOffice `4:25.2.3-2+deb13u8`。
- 解析环境：`D:\多智能体\.runtime-inspection\attachment-parser-20261027\venv\Scripts\python.exe`；离线模型为同目录 `models`。现在是正式依赖，新增 `PRODUCTION_RUNTIME.md` 标识，请保留。
- 前端：`assets/index-DVTJZQee.js` 与 `assets/index-CSdtnsWv.css`；全部文件与此前 36 项浏览器验收产物完全相同。本轮 TypeScript、32 项 Node 检查通过。
- JS SHA256：`e0897882ea24ed6c8a977c9e65d39ee04f700b28a27d2252116c8e6e9d4f19c2`；CSS SHA256：`2353db480f823a3c88ade29d4a6b29580fffe65bc45b91eca2d19e8f1c386abd`。
- 全量后端：462 passed、7 skipped、外联尝试 0。之后内容覆盖提示的定向回归 16/16 通过，未将其冒充全量重跑。最终 Ruff check/format 通过，322 个 Python 文件。
- 发布前检查、备份 manifest、正式迁移、切换、健康及数据保留：`.runtime/attachment-release-20261028/deployment/`。
- 前端构建和命令日志：`.runtime/attachment-release-20261028/frontend-validation-20261028-060417/`。
- 真实 API 八格式：`D:\多智能体\.runtime-inspection\attachment-release-smoke-20261028-live-02\release-smoke.json`，`passed=true`，耗时 74.61 秒。
- API 冒烟脚本：`scripts/attachments_smoke_release.py`，SHA256 `78b52ff45ad49e2881f090c23b2835ee680146e7a3f0cde56d79c0d981c3c289`。显式确认目标后只操作新建自制验收会话，不调用模型。
- 正式页面记录和截图：`.runtime/attachment-release-20261028/production-ui-20261028-061506/PRODUCTION_UI_REVIEW.md`。最终健康和会话归档见 deployment/final-validation.json，源码清单见 deployment/source-manifest.json。

## 当前边界及恢复

密码保护的旧 DOC 尚未验证支持，需先解密。转换版式保真、任意文档语义准确率、真实 DOC/VBA 全部变体及付费视觉模型效果不在本次通过范围。外链及自动宏的有效正对照使用 ODT 替代探针，详见 [DOC 验收](ATTACHMENT_DOCKER_20261028.md)。

漏读的嵌套表格、页眉页脚表格等会显示部分可用。静态解析不自动发送或调用对话模型 API；OCR/PDF 使用本地离线模型，视觉输入需当前对话模型明确支持。MinerU 是可选后续增强，不是当前必需组件。旧 DOC 使用时需 Docker Engine running；daemon 故障时删除尽力执行，容器内另有硬超时。工程环境沿用自己的输入限制。

如需回退，先核对本项目进程并另存切换后新增数据，再恢复旧前端/配置。保留 0015 和附件 CAS 的功能回退可避免丢失新附件；不要直接 downgrade 删除五表，或不核对新写入就覆盖旧库。备份中的 backend-source 是切换前磁盘源码（已含本方案），不是旧进程的内存版本，不能据此承诺任意跨版本自动降版。本次未执行回退。
