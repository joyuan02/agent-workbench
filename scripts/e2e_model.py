"""Loopback-only fake model for browser tests; never used by the normal start command."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread


class ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.endswith("/responses"):
            result = {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "# 浏览器测试成果\n\n来自受控测试服务，不是真实模型分析。",
                            }
                        ],
                    }
                ],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            }
        else:
            result = {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": "# 浏览器测试成果\n\n来自受控测试服务，不是真实模型分析。"
                        },
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }
        # Deterministic tool test model; arguments are supplied only by isolated E2E tasks.
        messages = body.get("input", body.get("messages", []))
        completed_tool = any(
            m.get("role") == "tool" or m.get("type") == "function_call_output" for m in messages
        )
        task = next(
            (m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), ""
        )
        try:
            task = json.loads(task).get("task", task)
        except (ValueError, TypeError):
            pass
        if isinstance(task, str) and "E2E_MANAGEMENT:" in task and not completed_tool:
            arguments = json.loads(task.split("E2E_MANAGEMENT:", 1)[1])
            call = {"name": "workbench_change_agents", "arguments": json.dumps(arguments)}
            if self.path.endswith("/responses"):
                result = {
                    "status": "completed",
                    "output": [{"type": "function_call", "call_id": "e2e-call", **call}],
                }
            else:
                result = {
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "content": None,
                                "tool_calls": [
                                    {"id": "e2e-call", "type": "function", "function": call}
                                ],
                            },
                        }
                    ]
                }
        if body.get("model") == "e2e-scenario":
            receipts = [m for m in messages if m.get("role") == "tool"]
            latest = {}
            if receipts:
                try:
                    latest = json.loads(receipts[-1].get("content", "{}"))
                    while isinstance(latest, dict) and "result" in latest and "state" not in latest:
                        latest = latest["result"]
                except (ValueError, TypeError):
                    latest = {}
            state = latest.get("state", {}) if isinstance(latest, dict) else {}
            goals = latest.get("visible_goals", {}) if isinstance(latest, dict) else {}
            if not receipts:
                name, arguments = "cap_scenario_observe", {}
            elif goals and all(state.get(k, -(10**9)) >= v for k, v in goals.items()):
                name, arguments = None, {}
            else:
                rules = latest.get("action_rules", []) if isinstance(latest, dict) else []
                allowed = [
                    r
                    for r in rules
                    if all(
                        state.get(k, -(10**9)) >= v
                        for k, v in r.get("requires_at_least", {}).items()
                    )
                ]
                chosen = next(
                    (r for r in allowed if r["name"] == "稳健开发"), next(iter(allowed), None)
                )
                name = "cap_scenario_act" if chosen else None
                arguments = (
                    {"name": chosen["name"], "expected_revision": latest["revision"]}
                    if chosen
                    else {}
                )
            message = {"content": "通过场景工具核对了状态，提交本轮结果。"}
            if name:
                message = {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "scenario-" + str(len(receipts)),
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(arguments, ensure_ascii=False),
                            },
                        }
                    ],
                }
            result = {
                "choices": [
                    {"finish_reason": "tool_calls" if name else "stop", "message": message}
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            }
        if body.get("model") == "e2e-navigation":
            text = "已生成工作区导航卡片，点击可打开工作区。"
            call = {
                "name": "cap_platform_navigate",
                "arguments": json.dumps({"destination": {"kind": "page", "page": "workspace"}}),
            }
            if self.path.endswith("/responses"):
                result = {
                    "status": "completed",
                    "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": text}]}
                    ]
                    if completed_tool
                    else [{"type": "function_call", "call_id": "e2e-navigation-call", **call}],
                    "usage": {
                        "input_tokens": 10,
                        "output_tokens": 5,
                        "input_tokens_details": {"cached_tokens": 3},
                        "output_tokens_details": {"reasoning_tokens": 2},
                    },
                }
            else:
                message = (
                    {"content": text}
                    if completed_tool
                    else {
                        "content": None,
                        "tool_calls": [
                            {"id": "e2e-navigation-call", "type": "function", "function": call}
                        ],
                    }
                )
                result = {
                    "choices": [
                        {
                            "finish_reason": "stop" if completed_tool else "tool_calls",
                            "message": message,
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 5,
                        "prompt_tokens_details": {},
                        "completion_tokens_details": {"reasoning_tokens": 2},
                    },
                }
        if body.get("model") == "e2e-body-tool":
            import re

            label = re.search(r"E2E_MENTION:([^\s]+)", task if isinstance(task, str) else "")
            mention = "@" + label[1] if label else ""
            draft_body = (
                "# 完整策略正文\n\n候选策略 S1：先访谈5人，再验证提醒需求。\n\n口径待确认：20-5=15。\n\n"
                + mention
            )
            if not completed_tool:
                result = {
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": draft_body,
                                "reasoning_content": "PRIVATE-E2E-REASONING",
                                "tool_calls": [
                                    {
                                        "id": "read-body",
                                        "type": "function",
                                        "function": {
                                            "name": "workbench_list_agents",
                                            "arguments": "{}",
                                        },
                                    }
                                ],
                            },
                        }
                    ]
                }
            else:
                system = messages[0].get("content", "")
                cached = re.search(r"不含思考内容）：([a-f0-9-]{36})", system)
                text = (
                    "[[publish_draft:" + cached[1] + "]]"
                    if cached and "本次请补交" in system
                    else "已完成交付。"
                )
                result = {"choices": [{"finish_reason": "stop", "message": {"content": text}}]}
        if (
            body.get("model") == "e2e-token-limit"
            and body.get("max_tokens", body.get("max_output_tokens", 0)) < 5000
        ):
            result = {
                "id": "e2e-incomplete",
                "choices": [
                    {"finish_reason": "length", "message": {"content": "未完成的测试片段"}}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2000},
            }
        if body.get("model") == "e2e-attachment-evidence":
            user_input = next(
                (m.get("content", "") for m in messages if m.get("role") == "user"), "{}"
            )
            payload = json.loads(user_input)
            documents = payload.get("attachments", [])
            outputs = [
                json.loads(m.get("content", m.get("output", "{}")))
                for m in messages
                if m.get("role") == "tool" or m.get("type") == "function_call_output"
            ]
            doc = documents[0] if documents else {}
            segments = outputs[-1].get("segments", []) if outputs else doc.get("segments", [])
            if doc.get("next_cursor") and not outputs:
                call = {
                    "name": "workbench_read_context",
                    "arguments": json.dumps(
                        {"source_id": doc["source_id"], "cursor": doc["next_cursor"]}
                    ),
                }
                result = {
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "e2e-evidence-read",
                                        "type": "function",
                                        "function": call,
                                    }
                                ],
                            },
                        }
                    ]
                }
            else:
                href = next((s["citation_href"] for s in segments if s.get("citation_href")), None)
                text = "# 自制来源验收\n\n此回复来自本机模拟服务，供核对读取范围与引用位置。"
                if href:
                    text += f"\n\n[原文定位]({href})"
                result = {
                    "choices": [{"finish_reason": "stop", "message": {"content": text}}],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10},
                }
        if not body.get("model"):
            self.send_response(400)
        else:
            self.send_response(200)
        if body.get("stream"):
            import time

            from e2e_stream import frames

            chunks = frames(
                result,
                "responses" if self.path.endswith("/responses") else "chat_completions",
                body.get("model"),
            )
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("x-request-id", "e2e-request-id")
            self.send_header("Content-Length", str(sum(len(c) for c in chunks)))
            self.end_headers()
            try:
                for chunk in chunks:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    if body.get("model") == "e2e-stream":
                        time.sleep(0.5)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if body.get("model") in ("e2e-web-six", "e2e-web-failure"):
            prefix = body["model"]
            if not completed_tool:
                result = {
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "e2e-web-call-" + str(i),
                                        "type": "function",
                                        "function": {
                                            "name": "cap_web_search",
                                            "arguments": json.dumps(
                                                {"query": prefix + "-" + str(i)}
                                            ),
                                        },
                                    }
                                    for i in range(6)
                                ],
                            },
                        }
                    ]
                }
            else:
                result = {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": "# 自制联网执行验收\n\n仅核对实际保存的工具回执，不提供真实电商销量或模型语义分析结论。"
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10},
                }
        payload = json.dumps(result, ensure_ascii=False).encode("utf8")
        self.send_header("Content-Type", "application/json")
        self.send_header("x-request-id", "e2e-request-id")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def start_model():
    server = ThreadingHTTPServer(("127.0.0.1", 8002), ModelHandler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server
