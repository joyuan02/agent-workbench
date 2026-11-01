import hashlib
import io
import stat
import zipfile

import httpx
import pytest
from sqlalchemy import select

from workbench.catalog.models import SkillFile, SkillVersion
from workbench.conversations.inputs import actor_snapshot
from workbench.conversations.models import ConversationMember
from workbench.errors import DomainError
from workbench.skills.github import GitHubFetcher, parse_url
from workbench.skills.packages import (
    MAX_CONTENT_CHARS,
    MAX_FILE_BYTES,
    MAX_SKILLS,
    packages_from_files,
    read_archive,
)
from workbench.skills.service import snapshot_skill

DOCUMENT = b"---\nname: test-review\ndescription: |\n  Evidence review.\nmetadata:\n  author: tester\nallowed-tools: Bash\n---\n# Review\nUse references/guide.md.\n"
SHA = "a" * 40
TREE = "b" * 40
SUBTREE = "c" * 40


def archive(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as value:
        for name, content in files.items():
            value.writestr(name, content)
    return stream.getvalue()


def upload(client, files, mode="files"):
    return client.post(
        "/api/skills/import/upload",
        data={"mode": mode},
        files=[("files", (p, data)) for p, data in files.items()],
    )


def test_markdown_import_metadata_dedup_and_changed_version(client):
    response = upload(client, {"SKILL.md": DOCUMENT})
    assert response.status_code == 201, response.text
    assert response.json()["created"] == 1
    skill_id = response.json()["skills"][0]["id"]
    skills = client.get("/api/skills").json()
    imported = next(s for s in skills if s["id"] == skill_id)
    assert imported["name"] == "test-review"
    assert imported["description"] == "Evidence review.\n"
    assert imported["metadata"]["metadata"] == {"author": "tester"}
    assert imported["metadata"]["allowed-tools"] == "Bash"
    assert imported["content"].startswith("# Review")
    assert imported["package_hash"]
    duplicate = upload(client, {"SKILL.md": DOCUMENT}).json()
    assert duplicate["existing"] == 1
    assert duplicate["skills"][0]["id"] == skill_id
    updated = upload(client, {"SKILL.md": DOCUMENT + b"New instructions.\n"}).json()
    assert updated["created"] == 1
    assert updated["skills"][0]["id"] != skill_id
    assert (
        next(s for s in client.get("/api/skills").json() if s["id"] == skill_id)["content"]
        == imported["content"]
    )


def test_github_then_windows_zip_reuses_original_package(client, database, monkeypatch):
    from workbench.skills import routes

    files = {
        "SKILL.md": DOCUMENT,
        "references/guide.md": b"# Guide\nTrace evidence.\n",
        "scripts/check.py": b"print('original')\n",
        "agents/openai.yaml": b"interface:\n  display_name: Review\n",
        "evals/evals.json": b'{\n  "tests": []\n}\n',
        "assets/data.bin": b"\x00\xff\r\n",
    }

    async def fetch(url):
        return files, {"kind": "github", "repository": "test/repo", "commit": SHA}

    monkeypatch.setattr(routes, "fetch_github", fetch)
    first = client.post("/api/skills/import/github", json={"url": "https://github.com/test/repo"})
    assert first.status_code == 201, first.text
    skill_id = first.json()["skills"][0]["id"]
    agent = client.post(
        "/api/agents",
        json={
            "name": "Bound original",
            "config": {
                "instructions": "Review",
                "skill_version_ids": [skill_id],
            },
        },
    ).json()
    with database.transaction() as db:
        before = snapshot_skill(db.get(SkillVersion, skill_id))
    windows_files = {
        "download/review/" + p: data.replace(b"\n", b"\r\n") if not p.endswith(".bin") else data
        for p, data in files.items()
    }
    result = upload(client, {"windows.zip": archive(windows_files)}).json()
    assert (result["created"], result["existing"], result["line_endings_reused"]) == (0, 1, 1)
    assert result["skills"][0]["id"] == skill_id
    assert result["skills"][0]["match"] == "line_endings"
    assert result["skills"][0]["source"]["kind"] == "github"
    assert len([s for s in client.get("/api/skills").json() if s["name"] == "test-review"]) == 1
    after_agent = next(a for a in client.get("/api/agents").json() if a["id"] == agent["id"])
    assert after_agent["version_id"] == agent["version_id"]
    assert after_agent["config"]["skill_version_ids"] == [skill_id]
    with database.transaction() as db:
        assert snapshot_skill(db.get(SkillVersion, skill_id)) == before
    for file in before["files"]:
        assert (
            client.get(f"/api/skills/{skill_id}/files/{file['id']}").content == files[file["path"]]
        )


@pytest.mark.parametrize(
    "path,changed",
    [
        ("references/guide.md", b"Changed evidence.\n"),
        ("scripts/check.py", b"print('changed')\n"),
        ("assets/data.bin", b"ASCII\r\n"),
        ("assets/unknown.data", b"ASCII\r\n"),
        ("SKILL.md", DOCUMENT.replace(b"Evidence review.", b"Changed metadata.")),
    ],
)
def test_same_body_changed_package_creates_explained_version(client, database, path, changed):
    files = {
        "SKILL.md": DOCUMENT,
        "references/guide.md": b"Original evidence.\n",
        "scripts/check.py": b"print('original')\n",
        "assets/data.bin": b"ASCII\n",
        "assets/unknown.data": b"ASCII\n",
    }
    first = upload(client, {"review.zip": archive(files)}).json()["skills"][0]
    with database.transaction() as db:
        before = snapshot_skill(db.get(SkillVersion, first["id"]))
    files[path] = changed
    response = upload(client, {"review.zip": archive(files)})
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["created"] == 1 and result["existing"] == 0
    assert result["skills"][0]["id"] != first["id"]
    assert result["skills"][0]["related_skills"] == [
        {
            "id": first["id"],
            "name": "test-review",
            "changed_files": [path],
            "body_unchanged": True,
        }
    ]
    with database.transaction() as db:
        assert snapshot_skill(db.get(SkillVersion, first["id"])) == before
        updated = db.get(SkillVersion, result["skills"][0]["id"])
        assert updated.content_hash == before["content_hash"]
        assert updated.package_hash != before["package_hash"]


@pytest.mark.parametrize("deleted", [None, "original", "duplicate", "both"])
def test_legacy_line_ending_duplicates_prefer_available_original(client, database, deleted):
    original_id = upload(client, {"SKILL.md": DOCUMENT}).json()["skills"][0]["id"]
    windows = DOCUMENT.replace(b"\n", b"\r\n")
    package = packages_from_files({"SKILL.md": windows}, {"kind": "archive"})[0]
    with database.transaction() as db:
        original = db.get(SkillVersion, original_id)
        duplicate = SkillVersion(
            name=original.name,
            description=original.description,
            content=original.content,
            content_hash=original.content_hash,
            package_hash=package.package_hash,
            source=package.source,
            created_at=original.created_at + 1,
            files=[
                SkillFile(
                    path="SKILL.md",
                    size=len(windows),
                    content_hash=hashlib.sha256(windows).hexdigest(),
                    is_text=True,
                    data=windows,
                )
            ],
        )
        db.add(duplicate)
        db.flush()
        duplicate_id = duplicate.id
        if deleted in {"original", "both"}:
            original.deleted_at = 1
        if deleted in {"duplicate", "both"}:
            duplicate.deleted_at = 1
    result = upload(client, {"SKILL.md": windows}).json()
    expected_id = duplicate_id if deleted == "original" else original_id
    assert result["skills"][0]["id"] == expected_id
    assert result["created"] == 0
    assert result["restored"] == int(deleted == "both")
    assert result["existing"] == int(deleted != "both")
    if deleted in {"duplicate", "both"}:
        with database.transaction() as db:
            assert db.get(SkillVersion, duplicate_id).deleted_at == 1


@pytest.mark.parametrize("extension", ["zip", "skill"])
def test_archive_preserves_files_downloads_and_frozen_runtime(
    client, database, settings, extension
):
    files = {
        "review/SKILL.md": DOCUMENT,
        "review/references/guide.md": b"# Guide\nTrace evidence.",
        "review/scripts/check.py": b"raise RuntimeError('must never execute')",
        "review/assets/data.bin": b"\x00\xff\x01",
    }
    response = upload(client, {"review." + extension: archive(files)})
    assert response.status_code == 201, response.text
    skill_id = response.json()["skills"][0]["id"]
    skill = next(s for s in client.get("/api/skills").json() if s["id"] == skill_id)
    assert {f["path"] for f in skill["files"]} == {p.removeprefix("review/") for p in files}
    for file in skill["files"]:
        url = f"/api/skills/{skill_id}/files/{file['id']}"
        downloaded = client.get(url)
        assert downloaded.content == files["review/" + file["path"]]
        assert downloaded.headers["content-disposition"].startswith("attachment;")
        preview = client.get(url + "/preview")
        assert preview.status_code == (422 if file["path"].endswith(".bin") else 200)
    other = client.get("/api/skills").json()[0]["id"]
    assert client.get(f"/api/skills/{other}/files/{skill['files'][0]['id']}").status_code == 404
    agent = client.post(
        "/api/agents",
        json={
            "name": "Imported reviewer",
            "config": {"instructions": "Review", "skill_version_ids": [skill_id]},
        },
    ).json()
    space = client.post(
        "/api/conversations",
        json={
            "kind": "workspace",
            "title": "Imported skill",
            "members": [{"agent_version_id": agent["version_id"], "alias": "R"}],
        },
    ).json()
    with database.transaction() as db:
        member = db.scalar(
            select(ConversationMember).where(ConversationMember.conversation_id == space["id"])
        )
        snapshot = actor_snapshot(db, member, settings)["skills"][0]
        from workbench.runtime.context_tools import perform
        from workbench.runtime.skill_context import skill_context

        sections, sources = skill_context([snapshot], "review")
        request = {"context_sources": sources}
        ref = perform(
            request, {"arguments": {"source_id": "skill:" + skill_id + ":references/guide.md"}}, db
        )
        assert ref.result["text"] == "# Guide\nTrace evidence."
        assert "Trace evidence." not in str(sections)
        assert "raise RuntimeError" not in str(sections)
        assert "scripts/check.py" in str(sections)
        assert (
            perform(
                request, {"arguments": {"source_id": "skill:" + skill_id + ":assets/data.bin"}}, db
            ).status
            == "rejected"
        )
        assert snapshot["package_hash"] == skill["package_hash"]


def test_folder_batch_nested_skills_and_atomic_failure(client):
    files = {
        "bundle/parent/SKILL.md": b"# Parent\nDo parent work.",
        "bundle/parent/references/a.txt": b"Parent notes",
        "bundle/parent/child/SKILL.md": b"# Child\nDo child work.",
        "bundle/parent/child/reference.md": b"Child notes",
    }
    response = upload(client, files, "folder")
    assert response.status_code == 201, response.text
    assert response.json()["created"] == 2
    imported = {
        s["name"]: s
        for s in client.get("/api/skills").json()
        if s["id"] in {v["id"] for v in response.json()["skills"]}
    }
    assert {f["path"] for f in imported["Parent"]["files"]} == {"SKILL.md", "references/a.txt"}
    assert {f["path"] for f in imported["Child"]["files"]} == {"SKILL.md", "reference.md"}
    before = len(client.get("/api/skills").json())
    failed = upload(
        client,
        {"valid/SKILL.md": b"# Valid", "bad/SKILL.md": b"---\nname: [invalid\n---\nbody"},
        "folder",
    )
    assert failed.status_code == 422
    assert len(client.get("/api/skills").json()) == before


def test_multiple_loose_markdown_files_use_headings_or_filenames(client):
    result = upload(client, {"first.md": b"# First\nMethod", "second.md": b"Second method"}).json()
    assert result["created"] == 2
    assert {s["name"] for s in result["skills"]} == {"First", "second"}


@pytest.mark.parametrize(
    "name",
    [
        "../escape.md",
        "/absolute.md",
        "C:/drive.md",
        "safe/../escape.md",
        "safe\\escape.md",
        "a/./b.md",
    ],
)
def test_unsafe_archive_paths_rejected(name):
    with pytest.raises(DomainError):
        data = archive({name.replace("\\", "/"): b"bad"})
        if "\\" in name:
            data = data.replace(name.replace("\\", "/").encode(), name.encode())
        read_archive(data)


def test_symlink_duplicate_missing_entry_and_invalid_zip_rejected(client):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as value:
        link = zipfile.ZipInfo("review/link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        value.writestr(link, "../../outside")
        value.writestr("review/SKILL.md", DOCUMENT)
    assert upload(client, {"bad.zip": stream.getvalue()}).status_code == 422
    assert upload(client, {"bad.skill": b"not a zip"}).status_code == 422
    assert upload(client, {"note.txt": b"no Skill"}, "folder").status_code == 422
    assert (
        upload(client, {"a/SKILL.md": DOCUMENT, "a/skill.md": DOCUMENT}, "folder").status_code
        == 422
    )


@pytest.mark.parametrize(
    "content",
    [
        b"---\nname: a\nno ending",
        b"---\nname: [bad\n---\nbody",
        b"---\nname: &a aaa\ndescription: *a\n---\nbody",
        b"\xff\xfe",
        b"",
        ("x" * (MAX_CONTENT_CHARS + 1)).encode(),
    ],
    ids=["unterminated-yaml", "invalid-yaml", "alias", "binary", "empty", "overlong"],
)
def test_invalid_documents_are_rejected(client, content):
    assert upload(client, {"method.md": content}).status_code == 422


def test_file_size_and_skill_count_limits(client):
    assert upload(client, {"big.md": b"x" * (MAX_FILE_BYTES + 1)}).status_code == 422
    files = {f"s{i}/SKILL.md": f"# Skill {i}".encode() for i in range(MAX_SKILLS + 1)}
    assert upload(client, {"many.zip": archive(files)}).status_code == 422
    assert (
        client.post("/api/skills", json={"name": "large", "content": "x" * 1000001}).status_code
        == 413
    )


def test_reference_budget_keeps_whole_files_and_does_not_truncate(client, database):
    result = upload(
        client,
        {
            "s/SKILL.md": b"# Budget",
            "s/references/a.md": b"a" * 30000,
            "s/references/b.md": b"b" * 30000,
        },
        "folder",
    ).json()
    with database.transaction() as db:
        snapshot = snapshot_skill(db.get(SkillVersion, result["skills"][0]["id"]))
        from workbench.runtime.context_tools import perform
        from workbench.runtime.skill_context import skill_context

        _, sources = skill_context([snapshot], "review")
        for path, expected in [("references/a.md", "a" * 30000), ("references/b.md", "b" * 30000)]:
            source_id = "skill:" + snapshot["id"] + ":" + path
            pages = [
                perform(
                    {"context_sources": sources},
                    {"arguments": {"source_id": source_id, "start": start, "length": 16000}},
                    db,
                ).result["text"]
                for start in (0, 16000)
            ]
            assert "".join(pages) == expected
    assert snapshot["manifest_version"] == 2
    assert not snapshot["omitted_files"]


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/a/b",
        "https://github.com.evil/a/b",
        "https://127.0.0.1/a/b",
        "https://user:secret@github.com/a/b",
        "https://github.com/a/b?token=secret",
        "https://github.com/a/b/issues/1",
    ],
)
def test_github_url_allowlist(url):
    with pytest.raises(DomainError):
        parse_url(url)


def github_handler(request):
    host, url = request.url.host, request.url.path
    if host == "api.github.com":
        if url == "/repos/test/repo":
            return httpx.Response(200, json={"default_branch": "main"})
        if url in {"/repos/test/repo/commits/main", "/repos/test/repo/commits/feature/topic"}:
            return httpx.Response(200, json={"sha": SHA, "commit": {"tree": {"sha": TREE}}})
        if url == "/repos/test/repo/git/trees/" + TREE:
            return httpx.Response(
                200,
                json={"tree": [{"path": "review", "type": "tree", "sha": SUBTREE}]}
                if not request.url.query
                else {
                    "tree": [
                        {
                            "path": "SKILL.md",
                            "type": "blob",
                            "mode": "100644",
                            "size": len(DOCUMENT),
                        }
                    ]
                },
            )
        if url == "/repos/test/repo/git/trees/" + SUBTREE:
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {
                            "path": "SKILL.md",
                            "type": "blob",
                            "mode": "100644",
                            "size": len(DOCUMENT),
                        },
                        {
                            "path": "references/guide.md",
                            "type": "blob",
                            "mode": "100644",
                            "size": 5,
                        },
                    ]
                },
            )
        return httpx.Response(422 if "/commits/" in url else 404)
    assert host == "raw.githubusercontent.com"
    assert f"/{SHA}/" in url  # Download must never use a mutable branch name.
    return httpx.Response(200, content=DOCUMENT if url.endswith("SKILL.md") else b"guide")


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/test/repo",
        "https://github.com/test/repo/tree/main/review",
        "https://github.com/test/repo/blob/main/review/SKILL.md",
        "https://raw.githubusercontent.com/test/repo/main/review/SKILL.md",
        "https://github.com/test/repo/tree/feature/topic/review",
    ],
)
async def test_github_repo_folder_file_and_slash_branch_pinned(url):
    async with httpx.AsyncClient(transport=httpx.MockTransport(github_handler)) as client:
        files, source = await GitHubFetcher(client).fetch(url)
    assert source["commit"] == SHA
    assert "SKILL.md" in files
    if "review" in url:
        assert files["references/guide.md"] == b"guide"
    assert packages_from_files(files, source)[0].source["commit"] == SHA


async def test_github_endpoint_and_actionable_errors(client, monkeypatch):
    from workbench.skills import routes

    async def fetch(url):
        async with httpx.AsyncClient(transport=httpx.MockTransport(github_handler)) as transport:
            return await GitHubFetcher(transport).fetch(url)

    monkeypatch.setattr(routes, "fetch_github", fetch)
    response = client.post(
        "/api/skills/import/github", json={"url": "https://github.com/test/repo/tree/main/review"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["created"] == 1
    assert response.json()["skills"][0]["source"]["commit"] == SHA
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(429))
    ) as transport:
        with pytest.raises(DomainError, match="访问频率"):
            await GitHubFetcher(transport).fetch("https://github.com/test/repo")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(302, headers={"Location": "http://localhost/private"})
        )
    ) as transport:
        with pytest.raises(DomainError, match="302"):
            await GitHubFetcher(transport).fetch("https://github.com/test/repo")


def test_upload_requires_token_and_origin(settings, database):
    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    from workbench.main import create_app

    settings.api_token = SecretStr("test-token")
    with TestClient(create_app(settings, database)) as secured:
        assert upload(secured, {"SKILL.md": DOCUMENT}).status_code == 401
        response = secured.post(
            "/api/skills/import/upload",
            files={"files": ("SKILL.md", DOCUMENT)},
            headers={"Authorization": "Bearer test-token", "Origin": "https://untrusted.example"},
        )
        assert response.status_code == 403


async def test_chunked_upload_body_limit():
    from workbench.request_limits import RequestBodyLimit

    async def unused_app(scope, receive, send):
        raise AssertionError("Oversized request must not reach parser")

    messages = [
        {"type": "http.request", "body": b"x" * 600000, "more_body": True},
        {"type": "http.request", "body": b"x" * 600000, "more_body": False},
    ]
    sent = []

    async def receive():
        return messages.pop(0)

    async def send(message):
        sent.append(message)

    await RequestBodyLimit(unused_app)(
        {"type": "http", "method": "POST", "path": "/api/skills"}, receive, send
    )
    assert sent[0]["status"] == 413


def test_loose_markdown_count_and_missing_folder_entrypoint(client):
    assert (
        upload(
            client, {f"s{i}.md": f"# Skill {i}".encode() for i in range(MAX_SKILLS + 1)}
        ).status_code
        == 422
    )
    assert upload(client, {"folder/README.md": b"# Readme"}, "folder").status_code == 422
    assert upload(client, {"folder.zip": archive({"README.md": b"# Readme"})}).status_code == 422


def test_metadata_dates_preserved_and_duplicate_keys_rejected(client):
    result = upload(
        client,
        {"SKILL.md": b"---\nname: date-example\nmetadata:\n  updated: 2026-10-21\n---\n# Method"},
    )
    assert result.status_code == 201
    skill_id = result.json()["skills"][0]["id"]
    skill = next(s for s in client.get("/api/skills").json() if s["id"] == skill_id)
    assert skill["metadata"]["metadata"]["updated"] == "2026-10-21"
    assert (
        upload(client, {"SKILL.md": b"---\nname: one\nname: two\n---\nMethod"}).status_code == 422
    )


@pytest.mark.asyncio
async def test_imported_references_reach_actual_model_request(client, database, settings):
    from tests.test_conversations import finish, requests, send

    result = upload(
        client,
        {
            "s/SKILL.md": DOCUMENT,
            "s/references/guide.md": b"FROZEN-REFERENCE",
            "s/scripts/run.py": b"FORBIDDEN-SCRIPT-CONTENT",
        },
        "folder",
    ).json()
    skill_id = result["skills"][0]["id"]
    agent = client.post(
        "/api/agents",
        json={
            "name": "Package runtime test",
            "config": {"instructions": "Review evidence", "skill_version_ids": [skill_id]},
        },
    ).json()
    space = client.post(
        "/api/conversations",
        json={
            "kind": "workspace",
            "title": "Actual request",
            "members": [{"agent_version_id": agent["version_id"], "alias": "R"}],
        },
    ).json()
    execution = send(client, space, "@R 执行审查", key="import-run")
    await finish(database, settings, [execution["id"]])
    request = requests(database, execution["id"])[0]
    system = request["messages"][0]["content"]
    assert "FROZEN-REFERENCE" not in system
    from workbench.runtime.context_tools import perform

    with database.transaction() as db:
        result = perform(
            request, {"arguments": {"source_id": "skill:" + skill_id + ":references/guide.md"}}, db
        )
        assert result.result["text"] == "FROZEN-REFERENCE"
    assert any(
        t["name"] == "workbench_read_context"
        for t in requests(database, execution["id"])[0]["tools"]
    )
    assert "FORBIDDEN-SCRIPT-CONTENT" not in system
    assert "scripts/run.py" in system
    detail = client.get(f"/api/conversations/{space['id']}").json()
    assert detail["executions"][0]["status"] == "succeeded"


def test_upgrade_preserves_existing_text_skills_and_bindings(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from workbench.config import PROJECT_ROOT
    from workbench.db import Database

    database = Database(f"sqlite:///{tmp_path / 'legacy.db'}")
    config = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "migrations"))
    with database.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "b4317d2c90ef")
        connection.execute(
            text(
                "INSERT INTO skill_versions (id,name,description,content,content_hash,created_at) VALUES ('legacy','Original','Purpose','Original instructions','hash',1)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO agents (id,name,description,revision,created_at) VALUES ('agent','Agent','',1,1)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO agent_versions (id,agent_id,version,config,created_at) VALUES ('version','agent',1,:config,1)"
            ),
            {"config": '{"skill_version_ids":["legacy"]}'},
        )
    database.migrate()
    database.migrate()
    with database.transaction() as db:
        skill = db.get(SkillVersion, "legacy")
        assert skill.content == "Original instructions" and skill.source == {} and skill.files == []
        assert (
            db.execute(text("SELECT config FROM agent_versions WHERE id='version'")).scalar()
            == '{"skill_version_ids":["legacy"]}'
        )
        assert db.execute(text("PRAGMA foreign_key_check")).first() is None
    database.close()
