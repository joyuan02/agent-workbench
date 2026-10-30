"""Fixed checks and paired cases. A score cannot certify real-world correctness."""

from workbench.common import fingerprint
from workbench.errors import DomainError
from workbench.evaluation.models import EvaluationRun
from workbench.runtime.verification import check_delivery

EVALUATOR_VERSION = "paired-explicit-checks/1"


def evaluate_case(case, content):
    checks = [
        {"kind": "required_text", "text": s, "passed": s in content} for s in case.required_text
    ]
    checks += [
        {"kind": "forbidden_text", "text": s, "passed": s not in content}
        for s in case.forbidden_text
    ]
    if case.rules:
        try:
            check_delivery(content, [r.model_dump() for r in case.rules])
            checks.append({"kind": "delivery_rules", "passed": True})
        except DomainError as exc:
            checks.append({"kind": "delivery_rules", "passed": False, "code": exc.code})
    return {
        "key": case.key,
        "split": case.split,
        "passed": all(c["passed"] for c in checks),
        "checks": checks,
        "output_hash": fingerprint(content),
        "chars": len(content),
    }


def create_comparison(session, data):
    config = {**data.model_dump(), "evaluator_version": EVALUATOR_VERSION}
    results = []
    for candidate in data.candidates:
        outcomes = [evaluate_case(case, candidate.outputs[case.key]) for case in data.cases]
        results.append(
            {
                "key": candidate.key,
                "label": candidate.label,
                "cases": outcomes,
                "passed": sum(o["passed"] for o in outcomes),
                "total": len(outcomes),
                "all_passed": all(o["passed"] for o in outcomes),
                "by_split": {
                    split: {
                        "passed": sum(o["passed"] for o in outcomes if o["split"] == split),
                        "total": sum(o["split"] == split for o in outcomes),
                    }
                    for split in ("train", "validation", "test")
                },
            }
        )
    row = EvaluationRun(
        title=data.title, config=config, config_hash=fingerprint(config), results=results
    )
    session.add(row)
    session.flush()
    return describe(row)


def describe(row, detail=True):
    return {
        "id": row.id,
        "title": row.title,
        "config_hash": row.config_hash,
        "evaluator_version": row.config["evaluator_version"],
        "results": row.results,
        "created_at": row.created_at,
        **({"config": row.config} if detail else {}),
        "scope": "只比较明确文本、结构和数值检查；未验证事实或语义，未调用模型或自动发布配置。",
    }
