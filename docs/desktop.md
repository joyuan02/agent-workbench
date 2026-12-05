# Windows 桌面版

MAC Workbench 桌面版适用于 Windows x64。安装包包含工作台、本地 API、后台执行器和它们使用的 Python 环境。安装后打开开始菜单里的 **MAC Workbench** 即可启动。日常使用无需单独启动原来的网页服务，也无需安装 Python、Node.js 或 Docker。

## 首次打开

- 从头使用时，选择创建新工作区。可先用演示模型试用，再到 **运行时 → 模型连接** 配置实际使用的模型。调用外部模型、联网搜索或 QQ 时，相关请求仍需联网。
- 从旧版网页工作台迁移时，先退出正在运行的旧服务。首次打开桌面版时选择导入，再选旧项目目录或其 `data` 文件夹。默认结构包含 `data/workbench.db`、`data/artifacts` 和 `data/secrets/channel.key`。旧版若在项目 `.env` 中设置了凭据加密密钥，请选择带原配置的项目目录。
- 导入复制并校验数据库、引用的附件、成果和连接密钥。智能体、项目、任务、聊天记录和保存到数据库的连接随资料迁移。旧项目 `.env` 中直接填写的完整默认模型配置也会加密保存。其他部署参数需要重新配置。使用自定义数据库或附件位置的旧工作区，需要先整理成受支持的目录结构。

桌面资料默认保存在 `%LOCALAPPDATA%\com.macworkbench.desktop\profile`，可与源码版的资料独立使用。迁移只写入新建资料目录，导入后两边的修改各自保存。需要恢复或继续迁移时，应先退出桌面应用，再备份整个资料目录，包含数据库、附件、成果和加密密钥。

## 在项目中读取本机文件

1. 在桌面版打开项目中的任务，点击**任务输入区 → 项目文件**。需要浏览子目录时，先勾选**包含子文件夹**，再点击**连接文件夹**，通过系统对话框选择文件夹。
2. 勾选文件后点击**导入到当前任务**。文件将以附件快照进入任务，可在附件区预览、选定阅读范围，并把所选内容用于运行。在工作流的运行预检中，先选定附件输入的来源任务，再点击**从项目文件导入**。解析完成后，在**已解析附件**中选中要运行的版本。
3. 再次从同一授权文件夹导入到同一任务时，相同内容复用当前版本，有改动的内容创建新版本。可在**设置 → 通用 → 本地文件夹授权**中按项目管理和撤销授权。此前导入的快照仍可在任务的附件区管理。

授权按项目保存。导入仅处理用户勾选的文件，每次可选至多 20 个。智能体按照任务的附件范围读取已导入内容。符号链接、目录联接和敏感目录受限，文件移动或权限变化后可能需要重新授权。

## 附件解析

桌面版附带文本、ZIP、DOCX、XLSX、PPTX 的基础解析、图片预览，以及 PDF 自带文字提取和页预览。PDF 版面和表格识别、扫描件和图片的本机 OCR 使用独立离线解析环境与模型。旧 Word `.doc` 和 Office 转换页预览依赖 Docker 与转换镜像。可通过附件区的**解析环境状态**核对当前应用的可用能力。

需要这些可选组件时，退出桌面版，在资料目录中创建 UTF-8 的 `attachment-settings.json`，只填已准备的配置项，再启动桌面版。

| 配置项 | 值 |
| --- | --- |
| `attachment_parser_python` | 独立解析环境的 `python.exe` 绝对路径 |
| `attachment_model_dir` | 离线模型目录的绝对路径 |
| `attachment_docker_cli` | `docker.exe` 的绝对路径 |
| `attachment_doc_image` | 旧 Word 转换镜像的固定 SHA-256 标识 |
| `attachment_office_image` | Office 页预览镜像的固定 SHA-256 标识 |

[独立解析环境指南](attachment-parser/README.md) · [Office 转换指南](ATTACHMENT_DOCKER_20261028.md)

## 后台与退出

关闭窗口时可以选择留在后台，任务继续运行。点击任务栏通知区域的 MAC 图标可返回工作台。使用托盘菜单的 **退出 MAC Workbench** 可同时结束应用和本地执行器。若首次启动失败，可查看默认资料目录上一级的 `desktop-runtime.log`。

## 从源码构建安装包

在 Windows x64 开发机安装 Node.js、Python 3.12+、Rust MSVC 工具链和 Visual Studio C++ Build Tools，运行 `powershell -ExecutionPolicy Bypass -File scripts/build_windows_desktop.ps1`。脚本按锁定依赖构建前端，校验并打包运行时，然后在 `desktop/src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis` 生成安装包。安装包包含离线 WebView2 安装组件。 [Tauri Windows 安装包文档](https://v2.tauri.app/distribute/windows-installer/)
