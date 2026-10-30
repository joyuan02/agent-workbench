import json

import pytest

from tests.test_attachments import document, publish, ref, room, upload
from tests.test_conversations import finish, send
from tests.test_framework import call_result, final
from workbench.runtime.providers import DemoProvider


def sources(client, database, settings):
    conversation = room(client)
    refs = []
    for i in range(2):
        value = upload(
            client,
            conversation,
            name=f"report-{i}.txt",
            body=f"report {i}".encode(),
            key=f"file-{i}",
        ).json()
        representation = publish(
            database,
            settings,
            document(
                *[
                    f"位置 {n} 无关内容" if n != 25 else f"预算对比 {i + 20} 万元"
                    for n in range(1, 31)
                ]
            ),
        )
        refs.append(ref(value, representation))
    return conversation, refs


def test_search_multiple_fixed_sources_and_deep_read(client, database, settings):
    conversation, refs = sources(client, database, settings)
    path = f"/api/conversations/{conversation['id']}/attachments"
    result = client.post(path + "/search", json={"query": "预算对比", "attachment_refs": refs})
    assert result.status_code == 200, result.text
    value = result.json()
    assert len(value["results"]) == 2 and value["index_complete"]
    for hit in value["results"]:
        selected = next(r for r in refs if r["version_id"] == hit["version_id"])
        read = client.post(
            path + "/search-read",
            json={
                "attachment_ref": selected,
                "selector": hit["read_arguments"]["selector"],
                "cursor": hit["read_arguments"]["cursor"],
            },
        )
        assert read.status_code == 200, read.text
        assert "预算对比" in read.json()["text"]
        assert hit["read_status"] == "search_snippet_only" and "citation_href" not in hit
    assert client.get(f"/api/conversations/{conversation['id']}").json()["executions"] == []


def test_search_respects_frozen_pages_and_no_answer_is_not_absence(client, database, settings):
    conversation, refs = sources(client, database, settings)
    refs[0]["selector"] = {"pages": [1]}
    value = client.post(
        f"/api/conversations/{conversation['id']}/attachments/search",
        json={"query": "预算对比", "attachment_refs": [refs[0]]},
    ).json()
    assert value["results"] == [] and value["result_status"] == "no_matching_parsed_text"
    assert value["scopes"][0]["segments"] == 1
    other = room(client)
    response = client.post(
        f"/api/conversations/{other['id']}/attachments/search",
        json={"query": "预算", "attachment_refs": refs},
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_model_search_then_backread_has_separate_evidence_and_exact_quote(
    client, database, settings, monkeypatch
):
    conversation, refs = sources(client, database, settings)
    count = 0

    async def complete(_self, request):
        nonlocal count
        count += 1
        if count == 1:
            return call_result(
                "workbench_search_attachments", {"query": "预算对比"}, number="search-1"
            )
        result = json.loads(request["messages"][-1]["content"])
        if count == 2:
            return call_result(
                "workbench_read_context", result["results"][0]["read_arguments"], number="read-1"
            )
        return final("对比依据。" + f"[来源]({result['segments'][0]['citation_href']})")

    monkeypatch.setattr(DemoProvider, "complete", complete)
    execution = send(client, conversation, "比较预算", attachment_refs=refs)
    await finish(database, settings, [execution["id"]])
    messages = client.get(f"/api/conversations/{conversation['id']}").json()["messages"]
    answer = messages[-1]
    assert answer.get("attachment_citations"), {"answer": answer, "calls": count}
    assert answer["attachment_citations"][0]["locator"] == {"page": 25}
    rows = client.get(f"/api/messages/{answer['id']}/attachment-evidence").json()["items"]
    assert sum(row["kind"] == "search" for row in rows) == 2
    assert sum(row["kind"] == "read" for row in rows) == 1
    assert all(row["state"] == "searched" for row in rows if row["kind"] == "search")


def test_search_invalid_expression_and_small_chinese_terms_are_bounded(client, database, settings):
    conversation, refs = sources(client, database, settings)
    path = f"/api/conversations/{conversation['id']}/attachments/search"
    for query in ["预算", "20", 'OR " NOT * --', "对比"]:
        response = client.post(path, json={"query": query, "attachment_refs": refs, "limit": 1})
        assert response.status_code == 200, response.text
        assert len(response.json()["results"]) <= 1
    assert (
        client.post(path, json={"query": " " * 5, "attachment_refs": refs}).status_code == 422
        or client.post(path, json={"query": " " * 5, "attachment_refs": refs}).status_code == 400
    )
