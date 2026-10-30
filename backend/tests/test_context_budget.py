import json

import pytest

from workbench.errors import DomainError
from workbench.runtime.context_budget import enforce_budget, select_context
from workbench.runtime.context_tools import perform
from workbench.runtime.skill_context import skill_context


def request(history, window=12000):
    return {
        "model_spec": {"max_output_tokens": 1000},
        "messages": [
            {"role": "system", "content": "不可修改的角色与权限"},
            {
                "role": "user",
                "content": json.dumps(
                    {"task": "不得更改预算25万元", "discussion_snapshot": history},
                    ensure_ascii=False,
                ),
            },
        ],
        "channel": {"config": {"context_window_tokens": window}},
    }


def test_full_premise_exceptions_causality_and_dissent_survive_estimate():
    original = (
        "只有先取得客户书面许可才能实施。\n"
        + "普通讨论内容。\n" * 5000
        + "除非撤回许可才停止。\n预计预算25万元。保留反对意见。"
    )
    data = request(
        [{"id": "old", "role": "assistant", "content": original}]
        + [{"id": str(i), "role": "assistant", "content": "近期原文"} for i in range(6)]
    )
    result = select_context(data)
    assert (
        json.loads(result["messages"][1]["content"])["discussion_snapshot"][0]["content"]
        == original
    )
    assert result["context_report"]["quality_gate"] == "originals_preserved"
    assert result["context_report"]["extractions"] == []
    assert result["messages"][0] == data["messages"][0]


def test_definite_overflow_stops_without_mutation():
    data = request([{"id": "user", "role": "user", "content": "完整要求" * 100000}], window=4000)
    with pytest.raises(DomainError) as caught:
        enforce_budget(select_context(data))
    assert caught.value.code == "context_budget"
    assert "完整要求" * 100000 in data["messages"][1]["content"]


def test_tool_groups_remain_whole_and_uncertain_estimate_does_not_delete():
    data = request([], 4000)
    data["messages"] += [
        {"role": "assistant", "tool_calls": [{"id": "x", "function": {"arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "x", "content": "x" * 20000},
    ]
    result = enforce_budget(select_context(data))
    assert result["messages"][-2:] == data["messages"][-2:]
    assert result["context_report"]["measurement"]["exact"] is False
    assert result["context_report"]["near_limit"]


def test_frozen_source_allowlist_and_progressive_references():
    sections, sources = skill_context(
        [
            {
                "id": "v1",
                "name": "skill",
                "content": "入口说明",
                "content_hash": "hash",
                "references": [
                    {"path": "refs/a.md", "content": "附件大段正文", "content_hash": "refhash"}
                ],
            }
        ],
        "goal",
    )
    assert "附件大段正文" not in str(sections)
    assert (
        perform(
            {"context_sources": sources}, {"arguments": {"source_id": "skill:v1:refs/a.md"}}
        ).result["text"]
        == "附件大段正文"
    )
    assert (
        perform({"context_sources": sources}, {"arguments": {"source_id": "other-task"}}).status
        == "rejected"
    )
