"""Interpret bounded machine reports without treating zero tests as a pass."""

from xml.etree import ElementTree


def junit_report(payload):
    text = payload.get("content", "")
    if (
        payload.get("encoding") != "utf-8"
        or "<!DOCTYPE" in text.upper()
        or "<!ENTITY" in text.upper()
    ):
        return {"status": "invalid_test_report", "tests": None}
    try:
        root = ElementTree.fromstring(text)
        suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
        if not suites:
            raise ValueError()
        counts = {
            k: sum(int(s.get(k, "0")) for s in suites)
            for k in ("tests", "failures", "errors", "skipped")
        }
        if (
            any(v < 0 or v > 1000000 for v in counts.values())
            or sum(counts[k] for k in ("failures", "errors", "skipped")) > counts["tests"]
        ):
            raise ValueError()
    except (ValueError, TypeError, ElementTree.ParseError):
        return {"status": "invalid_test_report", "tests": None}
    executed = counts["tests"] - counts["skipped"]
    return {
        "status": "no_tests_executed"
        if not executed
        else "reported_failures"
        if counts["failures"] or counts["errors"]
        else "reported_pass",
        **counts,
        "executed": executed,
        "evidence": "tool_produced_junit_report",
    }
