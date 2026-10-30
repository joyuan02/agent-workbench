"""Deterministic SSE fixtures for the isolated browser-test server."""

import json


def frames(result, protocol, model):
    def frame(data):
        return (
            "data: "
            + (data if isinstance(data, str) else json.dumps(data, ensure_ascii=False))
            + "\n\n"
        ).encode("utf8")

    if protocol == "responses":
        chunks = []
        for item in result.get("output", []):
            if item.get("type") == "message":
                for part in item.get("content", []):
                    if part.get("type") == "output_text":
                        chunks.append(
                            frame({"type": "response.output_text.delta", "delta": part["text"]})
                        )
        chunks.append(
            frame({"type": "response." + result.get("status", "completed"), "response": result})
        )
        return chunks
    chunks = []
    for choice in result.get("choices", []):
        message = dict(choice["message"])
        text = message.pop("content", "") or ""
        tools = message.get("tool_calls")
        if tools:
            message["tool_calls"] = [{"index": i, **call} for i, call in enumerate(tools)]
        if message:
            chunks.append(frame({"choices": [{"index": 0, "delta": message}]}))
        size = 8 if model == "e2e-stream" else max(1, len(text))
        for start in range(0, len(text), size):
            chunks.append(
                frame({"choices": [{"index": 0, "delta": {"content": text[start : start + size]}}]})
            )
        chunks.append(
            frame(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {},
                            "finish_reason": choice.get("finish_reason", "stop"),
                        }
                    ]
                }
            )
        )
    if result.get("usage"):
        chunks.append(frame({"choices": [], "usage": result["usage"]}))
    if model != "e2e-disconnect":
        chunks.append(frame("[DONE]"))
    return chunks
