"""Vendor continuation state is retained for replay, not exposed as public reasoning."""

from copy import deepcopy


def public_request(request):
    def visit(value):
        if isinstance(value, list):
            return [
                visit(item)
                for item in value
                if not isinstance(item, dict) or item.get("type") != "reasoning"
            ]
        if isinstance(value, dict):
            return {
                key: visit(item)
                for key, item in value.items()
                if key
                not in {"reasoning_content", "encrypted_content", "reasoning_text", "_on_stream"}
            }
        return value

    return visit(deepcopy(request))
