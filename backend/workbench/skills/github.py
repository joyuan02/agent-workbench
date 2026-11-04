"""Fetch public GitHub files at a pinned commit without invoking git or package code."""

import asyncio
import json
import re
import time
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

import httpx

from workbench.errors import DomainError
from workbench.skills.github_archive import archive_identity
from workbench.skills.packages import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    MAX_UPLOAD_BYTES,
    checked_files,
    ignored,
    invalid,
    read_archive,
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


def ref_candidates(location: GitHubLocation) -> list[tuple[str, tuple[str, ...]]]:
    # A full commit in the URL is an explicit pin, never a longer guessed branch.
    if re.fullmatch(r"[0-9a-fA-F]{40}", location.parts[0]):
        return [(location.parts[0], location.parts[1:])]
    return [
        ("/".join(location.parts[:count]), location.parts[count:])
        for count in range(min(len(location.parts), 10), 0, -1)
    ]


class GitHubFetcher:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def get(
        self,
        url: str,
        limit: int,
        missing_ok: bool = False,
        oversize_message: str = "GitHub 返回的数据过大，请选择更具体的 Skill 目录",
    ) -> bytes | None:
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
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk[: 8192 - len(body)])
                        if len(body) >= 8192:
                            break
                    message = body.decode("utf-8", errors="replace").lower()
                    limited = (
                        response.status_code == 429
                        or response.headers.get("x-ratelimit-remaining") == "0"
                        or "rate limit" in message
                        or "abuse detection" in message
                    )
                    if not limited:
                        raise DomainError(
                            "github_forbidden",
                            "GitHub 拒绝访问该资源，请确认仓库公开可读，并检查网络访问限制",
                            502,
                        )
                    details = {}
                    try:
                        wait = int(response.headers.get("retry-after", "0"))
                        if wait <= 0:
                            wait = int(response.headers.get("x-ratelimit-reset", "0")) - int(
                                time.time()
                            )
                        if wait > 0:
                            details["retry_after_seconds"] = min(wait, 86400)
                    except ValueError:
                        pass
                    raise DomainError(
                        "github_rate_limit",
                        "GitHub 当前网络出口的访问频率受限，请稍后重试或下载后上传",
                        429,
                        details,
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
                        raise invalid(oversize_message)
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
        try:
            return await self.fetch_api(url, location)
        except DomainError as exc:
            if exc.code != "github_rate_limit":
                raise
            try:
                return await self.fetch_archive(url, location)
            except DomainError as archive_error:
                raise DomainError(
                    archive_error.code,
                    "GitHub API 的公共访问额度受限，官方归档下载也未完成：" + archive_error.message,
                    archive_error.status,
                    archive_error.details or exc.details,
                ) from archive_error

    async def fetch_archive(
        self, url: str, location: GitHubLocation
    ) -> tuple[dict[str, bytes], dict]:
        candidates = [("HEAD", ())] if location.kind == "repo" else ref_candidates(location)
        for ref, path_parts in candidates:
            data = await self.get(
                f"https://codeload.github.com/{location.owner}/{location.repo}/zip/"
                + quote(ref, safe=""),
                MAX_UPLOAD_BYTES,
                missing_ok=True,
                oversize_message="仓库归档超过 22 MiB，请下载目标 Skill 后使用文件夹导入",
            )
            if data is None:
                continue
            root, sha = archive_identity(data, ref)
            selected, single_file = selected_path(location, path_parts)
            files = read_archive(
                data,
                prefix=root + ("/" + selected if selected else ""),
                single_file=single_file,
            )
            return files, {
                "kind": "github",
                "single_file": single_file,
                "url": url.strip(),
                "repository": f"{location.owner}/{location.repo}",
                "commit": sha,
                "ref": ref,
                "path": selected,
                "transport": "archive",
            }
        raise DomainError(
            "github_not_found",
            "未找到公开仓库、分支或目录；私有仓库请先下载后上传",
            422,
        )

    async def fetch_api(self, url: str, location: GitHubLocation) -> tuple[dict[str, bytes], dict]:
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
            for ref, candidate_path in ref_candidates(location):
                commit = await self.api(base + "/commits/" + quote(ref, safe=""), missing_ok=True)
                if commit is not None:
                    path_parts = candidate_path
                    break
            if commit is None:
                raise invalid("未找到 GitHub 分支或提交，请检查链接")
        sha = commit.get("sha", "")
        tree_sha = commit.get("commit", {}).get("tree", {}).get("sha", "")
        if not re.fullmatch(r"[0-9a-f]{40}", sha) or not re.fullmatch(r"[0-9a-f]{40}", tree_sha):
            raise DomainError("github_response", "GitHub 提交数据不完整", 502)
        selected, single_file = selected_path(location, path_parts)
        path_parts = tuple(selected.split("/")) if selected else ()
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
    # goes to an explicit GitHub API/raw/codeload host; importing never invokes a shell.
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


def selected_path(location: GitHubLocation, path_parts: tuple[str, ...]) -> tuple[str, bool]:
    selected = "/".join(path_parts)
    if selected:
        safe_path(selected)
    single_file = location.kind == "blob"
    if single_file and not selected.lower().endswith(".md"):
        raise invalid("GitHub 文件链接必须指向 Markdown 文件；完整包请使用目录链接")
    # A SKILL.md link imports its whole containing package, including references.
    if single_file and path_parts[-1].casefold() == "skill.md":
        selected = "/".join(path_parts[:-1])
        single_file = False
    return selected, single_file
