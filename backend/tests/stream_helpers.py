"""Turn full fake responses into deterministic SSE, without external network calls."""

import json

import httpx


def sse_response(request, response):
    if (
        not json.loads(request.content).get("stream")
        or response.status_code != 200
        or "application/json" not in response.headers.get("content-type", "")
    ):
        return response
    data = response.json()
    events = []
    if request.url.path.endswith("/responses"):
        for item in data.get("output", []):
            if item.get("type") == "message":
                for part in item.get("content", []):
                    if part.get("type") == "output_text":
                        events.append({"type": "response.output_text.delta", "delta": part["text"]})
        events.append({"type": "response." + data.get("status", "completed"), "response": data})
    else:
        for choice in data.get("choices", []):
            delta = dict(choice["message"])
            if delta.get("tool_calls"):
                delta["tool_calls"] = [
                    {"index": i, **call} for i, call in enumerate(delta["tool_calls"])
                ]
            events.append(
                {
                    "id": data.get("id"),
                    "choices": [
                        {
                            "index": 0,
                            "delta": delta,
                            "finish_reason": choice.get("finish_reason", "stop"),
                        }
                    ],
                }
            )
        if data.get("usage"):
            events.append({"choices": [], "usage": data["usage"]})
    content = "".join("data: " + json.dumps(e, ensure_ascii=False) + "\n\n" for e in events)
    if not request.url.path.endswith("/responses"):
        content += "data: [DONE]\n\n"
    return httpx.Response(
        200,
        content=content.encode(),
        headers={**response.headers, "content-type": "text/event-stream"},
    )
