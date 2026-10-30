"""Respect provider admission feedback without retrying ambiguous generation."""

import random
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime


def retry_delay(headers):
    raw = headers.get("retry-after")
    if raw:
        try:
            return max(0, float(raw))
        except ValueError:
            try:
                return max(0, (parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds())
            except (ValueError, TypeError):
                pass
    for key in ("x-ratelimit-reset-requests", "x-ratelimit-reset"):
        raw = headers.get(key, "")
        try:
            if raw.endswith("ms"):
                return max(0, float(raw[:-2]) / 1000)
            if raw.endswith("s"):
                return max(0, float(raw[:-1]))
            if raw:
                return max(0, float(raw) - datetime.now(UTC).timestamp())
        except ValueError:
            pass
    return 0


def backoff(retry, details):
    delay = details.get("diagnostics", {}).get("retry_after_seconds", 0)
    return max(delay, min(30, 2**retry) + random.uniform(0, 0.5))
