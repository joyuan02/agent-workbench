# GitHub Skill 导入

公开仓库、目录和 Markdown 链接均可导入。指向 `SKILL.md` 的链接会导入其所在目录，保留参考文件、模板和其他包内文件。

## v0.14.1：公共 API 额度受限时继续导入

GitHub 未鉴权 API 的额度按网络出口计算。个人长时间没有导入，仍可能遇到共享出口的额度耗尽。

导入器优先使用 GitHub API，获取提交并按固定版本下载文件。确认遇到 API 限频时，会停止该次导入的 API 请求，改从 GitHub 官方归档服务下载同一公开仓库的快照，然后仅导入选定路径。

- 从归档的 Git 提交标识记录实际版本；显式指定完整提交 SHA 时必须完全匹配。
- 保留 `SKILL.md` 所在目录及附带文件，重复内容沿用原有复用逻辑。
- 普通访问拒绝与真实限频分开提示，不将所有 HTTP 403 当成限频。
- 不自动跟随重定向，不调用 git、shell 或包内代码；归档只在内存中读取。
- 继续校验文件路径、符号链接、特殊文件、加密、文件数量及大小。

归档下载最多 22 MiB，选定内容最多 512 个文件、单文件 4 MiB、总计 20 MiB。大仓库或带有子模块配置的仓库可能无法通过归档完整核验，此时请下载目标 Skill 后使用文件夹导入。私有仓库仍需下载后上传。

方法参考：[GitHub API 额度说明](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)、[Git archive 提交标识](https://git-scm.com/docs/git-archive)。
