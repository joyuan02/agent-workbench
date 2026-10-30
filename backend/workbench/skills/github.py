"""Fetch public GitHub files at a pinned commit without invoking git or package code."""

import asyncio
import json
import re
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

import httpx

from workbench.errors import DomainError
from workbench.skills.packages import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    checked_files,
    ignored,
    invalid,
    safe_path,
)


@dataclass(frozen=True)
class GitHubLocation:
    owner: str
    repo: str
    parts: tuple[str, ...]
    kind: str


def parse_url(value: str) -> GitHubLocation:
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except ValueError as exc:
        raise invalid("GitHub 链接格式无效") from exc
    if (
        parsed.scheme != "https"
        or parsed.hostname not in {"github.com", "www.github.com", "raw.githubusercontent.com"}
        or parsed.username
        or parsed.password
        or port not in (None, 443)
        or parsed.query
    ):
        raise invalid("请输入公开仓库的 HTTPS GitHub 仓库、目录或 Markdown 文件链接")
    parts = tuple(unquote(p) for p in parsed.path.strip("/").split("/"))
    if (
        len(parts) < 2
        or not re.fullmatch(r"[A-Za-z0-9_.-]+", parts[0])
        or not re.fullmatch(r"[A-Za-z0-9_.-]+", parts[1])
    ):
        raise invalid("GitHub 链接缺少有效的仓库名称")
    repo = parts[1].removesuffix(".git")
    if not repo or repo in {".", ".."} or parts[0] in {".", ".."}:
        raise invalid("GitHub 仓库名称无效")
    if parsed.hostname == "raw.githubusercontent.com":
        if len(parts) < 4:
            raise invalid("原始文件链接缺少分支和文件路径")
        return GitHubLocation(parts[0], repo, parts[2:], "blob")
    if len(parts) == 2:
        return GitHubLocation(parts[0], repo, (), "repo")
    if len(parts) < 4 or parts[2] not in {"tree", "blob"}:
        raise invalid("请使用 GitHub 仓库首页、tree 目录或 blob 文件链接")
    return GitHubLocation(parts[0], repo, parts[3:], parts[2])


class GitHubFetcher:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def get(self, url: str, limit: int, missing_ok: bool = False) -> bytes | None:
        try:
            async with self.client.stream("GET", url, follow_redirects=False) as response:
                if response.status_code == 404 or (missing_ok and response.status_code == 422):
                    if missing_ok:
                        return None
                    raise DomainError(
                        "github_not_found",
                        "未找到公开仓库、分支或目录；私有仓库请先下载后上传",
                        422,
                    )
                if response.status_code in {403, 429}:
                    raise DomainError(
                        "github_rate_limit", "GitHub 限制了访问频率，请稍后重试或下载后上传", 429
                    )
                if response.status_code != 200:
                    raise DomainError(
                        "github_response",
                        f"GitHub 返回 {response.status_code}，请检查链接或稍后重试",
                        502,
                    )
                result = bytearray()
                async for chunk in response.aiter_bytes():
                    result.extend(chunk)
                    if len(result) > limit:
                        raise invalid("GitHub 返回的数据过大，请选择更具体的 Skill 目录")
                return bytes(result)
        except httpx.RequestError as exc:
            raise DomainError(
                "github_connection", "连接 GitHub 失败，请检查网络或下载 Skill 后上传", 502
            ) from exc

    async def api(self, path: str, missing_ok: bool = False) -> dict | None:
        data = await self.get("https://api.github.com" + path, 12 * 1024 * 1024, missing_ok)
        if data is None:
            return None
        try:
            value = json.loads(data)
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except (ValueError, UnicodeDecodeError) as exc:
            raise DomainError("github_response", "GitHub 返回了无效数据", 502) from exc

    async def fetch(self, url: str) -> tuple[dict[str, bytes], dict]:
        location = parse_url(url)
        base = f"/repos/{location.owner}/{location.repo}"
        path_parts: tuple[str, ...] = ()
        if location.kind == "repo":
            repo = await self.api(base)
            ref = repo.get("default_branch", "main")
            commit = await self.api(base + "/commits/" + quote(ref, safe=""))
        else:
            commit = None
            # Try longest ref first, including branches containing '/'. No mutable ref is
            # used after resolution: both directory enumeration and files use this SHA.
            for count in range(min(len(location.parts), 10), 0, -1):
                ref = "/".join(location.parts[:count])
                commit = await self.api(base + "/commits/" + quote(ref, safe=""), missing_ok=True)
                if commit is not None:
                    path_parts = location.parts[count:]
                    break
            if commit is None:
                raise invalid("未找到 GitHub 分支或提交，请检查链接")
        sha = commit.get("sha", "")
        tree_sha = commit.get("commit", {}).get("tree", {}).get("sha", "")
        if not re.fullmatch(r"[0-9a-f]{40}", sha) or not re.fullmatch(r"[0-9a-f]{40}", tree_sha):
            raise DomainError("github_response", "GitHub 提交数据不完整", 502)
        selected = "/".join(path_parts)
        if selected:
            safe_path(selected)
        single_file = location.kind == "blob"
        if single_file and not selected.lower().endswith(".md"):
            raise invalid("GitHub 文件链接必须指向 Markdown 文件；完整包请使用目录链接")
        # A SKILL.md link imports its whole containing package, including references.
        if single_file and path_parts[-1].casefold() == "skill.md":
            path_parts = path_parts[:-1]
            selected = "/".join(path_parts)
            single_file = False
        if single_file:
            data = await self.get(
                f"https://raw.githubusercontent.com/{location.owner}/{location.repo}/{sha}/{quote(selected, safe='/')}",
                MAX_FILE_BYTES,
            )
            files = checked_files([(path_parts[-1], data)])
        else:
            for component in path_parts:
                tree = await self.api(base + "/git/trees/" + tree_sha)
                entry = next((e for e in tree.get("tree", []) if e.get("path") == component), None)
                if entry is None or entry.get("type") != "tree":
                    raise invalid("GitHub 链接中的目录不存在")
                tree_sha = entry["sha"]
            tree = await self.api(base + "/git/trees/" + tree_sha + "?recursive=1")
            if tree.get("truncated"):
                raise invalid("仓库目录过大，请选择具体的 Skill 目录")
            entries = []
            total = 0
            for entry in tree.get("tree", []):
                file_path = safe_path(entry["path"])
                if ignored(file_path) or entry.get("type") == "tree":
                    continue
                if entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
                    raise invalid("GitHub 目录不能包含符号链接或子模块")
                size = entry.get("size", MAX_FILE_BYTES + 1)
                total += size
                if size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES or len(entries) >= MAX_FILES:
                    raise invalid("GitHub 目录超过导入限制，请选择更具体的 Skill 目录")
                entries.append(file_path)
            semaphore = asyncio.Semaphore(4)

            async def download(file_path: str):
                async with semaphore:
                    raw_url = (
                        f"https://raw.githubusercontent.com/{location.owner}/{location.repo}/{sha}/"
                    )
                    if selected:
                        raw_url += quote(selected, safe="/") + "/"
                    data = await self.get(raw_url + quote(file_path, safe="/"), MAX_FILE_BYTES)
                    return file_path, data

            # TaskGroup cancels remaining transfers on failure; preserve DomainError.
            try:
                async with asyncio.TaskGroup() as group:
                    tasks = [group.create_task(download(p)) for p in entries]
            except ExceptionGroup as exc:
                error = exc.exceptions[0]
                if isinstance(error, DomainError):
                    raise error from exc
                raise
            files = checked_files([task.result() for task in tasks])
        return files, {
            "kind": "github",
            "single_file": single_file,
            "url": url.strip(),
            "repository": f"{location.owner}/{location.repo}",
            "commit": sha,
            "ref": ref,
            "path": selected,
        }


async def fetch_github(url: str) -> tuple[dict[str, bytes], dict]:
    parse_url(url)
    # Do not follow redirects or consume server-provided download URLs. Every request
    # goes to an explicit GitHub API/raw host; importing never invokes a shell.
    async with httpx.AsyncClient(
        timeout=15,
        headers={
            "User-Agent": "Agent-Workbench-Skill-Importer",
            "Accept": "application/vnd.github+json",
        },
    ) as client:
        try:
            return await asyncio.wait_for(GitHubFetcher(client).fetch(url), timeout=90)
        except TimeoutError as exc:
            raise DomainError(
                "github_timeout", "GitHub 导入超时，请稍后重试或下载后上传", 504
            ) from exc
