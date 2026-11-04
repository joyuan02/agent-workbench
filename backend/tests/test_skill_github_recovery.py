import io
import stat
import zipfile

import httpx
import pytest

from workbench.errors import DomainError
from workbench.skills.github import GitHubFetcher
from workbench.skills.packages import MAX_FILE_BYTES, packages_from_files, read_archive

SHA = "a" * 40
OTHER_SHA = "b" * 40
DOCUMENT = b"---\nname: review\ndescription: Evidence review\n---\n# Review\nCheck evidence."


def archive(files=None, *, comment=SHA, symlink=None):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.comment = comment.encode()
        for path, data in (files or {"repo-main/review/SKILL.md": DOCUMENT}).items():
            bundle.writestr(path, data)
        if symlink:
            entry = zipfile.ZipInfo(symlink)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            bundle.writestr(entry, "../../private")
    return output.getvalue()


@pytest.mark.parametrize(
    ("url", "ref", "path", "single_file"),
    [
        ("https://github.com/test/repo", "HEAD", "", False),
        ("https://github.com/test/repo/tree/main/review", "main", "review", False),
        ("https://github.com/test/repo/blob/main/review/SKILL.md", "main", "review", False),
        (
            "https://raw.githubusercontent.com/test/repo/main/review/SKILL.md",
            "main",
            "review",
            False,
        ),
        (
            "https://github.com/test/repo/tree/feature/topic/review",
            "feature/topic",
            "review",
            False,
        ),
        (f"https://github.com/test/repo/tree/{SHA}/review", SHA, "review", False),
        ("https://github.com/test/repo/blob/v1/docs/guide.md", "v1", "docs/guide.md", True),
    ],
)
async def test_api_rate_limit_recovers_whole_selected_package(url, ref, path, single_file):
    requests = []
    data = archive(
        {
            "repo-main/review/SKILL.md": DOCUMENT,
            "repo-main/review/references/guide.md": b"evidence",
            "repo-main/review/agents/openai.yaml": b"interface: {}",
            "repo-main/docs/guide.md": b"# Standalone guide",
            "repo-main/unrelated/secret.txt": b"not selected",
        }
    )

    def handler(request):
        requests.append(request.url)
        if request.url.host == "api.github.com":
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
        assert request.url.host == "codeload.github.com"
        if request.url.path == "/test/repo/zip/" + ref:
            return httpx.Response(200, content=data)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        files, source = await GitHubFetcher(client).fetch(url)
    assert len([r for r in requests if r.host == "api.github.com"]) == 1
    assert source["commit"] == SHA
    assert source["ref"] == ref
    assert source["path"] == path
    assert source["single_file"] == single_file
    assert source["transport"] == "archive"
    if single_file:
        assert files == {"guide.md": b"# Standalone guide"}
    elif path:
        assert files == {
            "SKILL.md": DOCUMENT,
            "references/guide.md": b"evidence",
            "agents/openai.yaml": b"interface: {}",
        }
    else:
        assert files["review/SKILL.md"] == DOCUMENT
    assert packages_from_files(files, source)


@pytest.mark.parametrize(
    ("status", "headers", "body", "code", "fallback"),
    [
        (403, {}, {"message": "Forbidden"}, "github_forbidden", False),
        (403, {}, {"message": "Resource not accessible"}, "github_forbidden", False),
        (403, {"x-ratelimit-remaining": "12"}, {"message": "Forbidden"}, "github_forbidden", False),
        (403, {}, {"message": "You have exceeded a secondary rate limit"}, None, True),
        (403, {"x-ratelimit-remaining": "0"}, {}, None, True),
        (429, {"retry-after": "30"}, {}, None, True),
    ],
)
async def test_only_rate_limits_trigger_archive_recovery(status, headers, body, code, fallback):
    archives = []

    def handler(request):
        if request.url.host == "api.github.com":
            return httpx.Response(status, headers=headers, json=body)
        archives.append(request.url)
        assert request.url.host == "codeload.github.com"
        return httpx.Response(200, content=archive())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        if code:
            with pytest.raises(DomainError) as failure:
                await GitHubFetcher(client).fetch("https://github.com/test/repo")
            assert failure.value.code == code
            assert "频率" not in failure.value.message
        else:
            await GitHubFetcher(client).fetch("https://github.com/test/repo")
    assert bool(archives) == fallback


async def test_later_api_failure_restarts_from_one_consistent_archive():
    def handler(request):
        if request.url.host == "api.github.com":
            if request.url.path.endswith("/commits/main"):
                return httpx.Response(200, json={"sha": SHA, "commit": {"tree": {"sha": SHA}}})
            if "/git/trees/" in request.url.path:
                return httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
            return httpx.Response(422)
        assert request.url.host == "codeload.github.com"
        if request.url.path.endswith("/zip/main"):
            return httpx.Response(200, content=archive(comment=OTHER_SHA))
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        files, source = await GitHubFetcher(client).fetch(
            "https://github.com/test/repo/tree/main/review"
        )
    assert files == {"SKILL.md": DOCUMENT}
    assert source["commit"] == OTHER_SHA


@pytest.mark.parametrize("comment", ["", "main", "a" * 39, "z" * 40])
async def test_archive_must_include_full_commit_identity(comment):
    def handler(request):
        if request.url.host == "api.github.com":
            return httpx.Response(429)
        return httpx.Response(200, content=archive(comment=comment))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DomainError, match="提交标识"):
            await GitHubFetcher(client).fetch("https://github.com/test/repo")


async def test_explicit_commit_cannot_be_replaced_by_another_archive():
    def handler(request):
        if request.url.host == "api.github.com":
            return httpx.Response(429)
        return httpx.Response(200, content=archive(comment=OTHER_SHA))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DomainError, match="提交标识"):
            await GitHubFetcher(client).fetch(f"https://github.com/test/repo/tree/{SHA}/review")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (archive({"repo-main/review/../private": b"bad"}), "不安全"),
        (archive({"/repo-main/review/SKILL.md": DOCUMENT}), "不安全"),
        (archive().replace(b"review/SKILL.md", b"review\\SKILL.md"), "不安全"),
        (archive(symlink="repo-main/review/linked"), "符号链接"),
        (
            archive(
                {"repo-main/review/SKILL.md": DOCUMENT, "repo-main/.gitmodules": b"[submodule]"}
            ),
            "子模块",
        ),
        (
            archive({"repo-main/review/SKILL.md": DOCUMENT, "another/SKILL.md": DOCUMENT}),
            "目录结构",
        ),
        (b"not an archive", "提交标识"),
    ],
    ids=["traversal", "absolute", "backslash", "symlink", "submodule", "roots", "malformed"],
)
async def test_archive_recovery_keeps_package_safety_checks(data, message):
    def handler(request):
        if request.url.host == "api.github.com":
            return httpx.Response(429)
        return httpx.Response(200, content=data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DomainError, match=message):
            await GitHubFetcher(client).fetch("https://github.com/test/repo/tree/main/review")


def test_repository_selection_does_not_inflate_unrelated_large_files():
    data = archive(
        {"repo-main/review/SKILL.md": DOCUMENT, "repo-main/large.dat": b"x" * (MAX_FILE_BYTES + 1)}
    )
    assert read_archive(data, prefix="repo-main/review") == {"SKILL.md": DOCUMENT}
    with pytest.raises(DomainError, match="4 MiB"):
        read_archive(data)


def test_selected_files_keep_size_and_count_limits():
    with pytest.raises(DomainError, match="4 MiB"):
        read_archive(
            archive({"repo-main/review/large.dat": b"x" * (MAX_FILE_BYTES + 1)}),
            prefix="repo-main/review",
        )
    with pytest.raises(DomainError, match="512"):
        read_archive(
            archive({f"repo-main/review/{i}.md": b"x" for i in range(513)}),
            prefix="repo-main/review",
        )


async def test_archive_redirect_is_not_followed():
    def handler(request):
        if request.url.host == "api.github.com":
            return httpx.Response(429)
        assert request.url.host == "codeload.github.com"
        return httpx.Response(302, headers={"Location": "http://localhost/private"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DomainError, match="302"):
            await GitHubFetcher(client).fetch("https://github.com/test/repo")


async def test_both_transports_limited_preserve_retry_delay():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(429, headers={"retry-after": "30"}))
    ) as client:
        with pytest.raises(DomainError) as failure:
            await GitHubFetcher(client).fetch("https://github.com/test/repo")
    assert failure.value.code == "github_rate_limit"
    assert failure.value.status == 429
    assert failure.value.details["retry_after_seconds"] == 30


async def test_import_endpoint_recovers_and_reuses_identical_package(client, monkeypatch):
    from workbench.skills import routes

    data = archive(
        {"repo-main/review/SKILL.md": DOCUMENT, "repo-main/review/references/guide.md": b"source"}
    )

    def handler(request):
        if request.url.host == "api.github.com":
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
        if request.url.path.endswith("/zip/main"):
            return httpx.Response(200, content=data)
        return httpx.Response(404)

    async def fetch(url):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
            return await GitHubFetcher(transport).fetch(url)

    monkeypatch.setattr(routes, "fetch_github", fetch)
    url = "https://github.com/test/repo/blob/main/review/SKILL.md"
    first = client.post("/api/skills/import/github", json={"url": url})
    assert first.status_code == 201, first.text
    assert first.json()["created"] == 1
    imported = first.json()["skills"][0]
    skill = next(s for s in client.get("/api/skills").json() if s["id"] == imported["id"])
    assert skill["source"]["commit"] == SHA
    assert {f["path"] for f in skill["files"]} == {"SKILL.md", "references/guide.md"}
    second = client.post("/api/skills/import/github", json={"url": url})
    assert second.status_code == 201, second.text
    assert second.json()["created"] == 0
    assert second.json()["existing"] == 1
    assert second.json()["skills"][0]["id"] == skill["id"]
