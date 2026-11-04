"""Fixed behavior cases, independent of a model's self-reported quality score."""

from copy import deepcopy

import pytest

from workbench.assurance.runtime import validate_report
from workbench.assurance.schemas import WorkSubmission
from workbench.errors import DomainError

BODY = "合计795元，剩余105元。仍需真实试教，不能推断六组并行可行。"
QUESTION = {
    "key": "Q1",
    "question": "六组并行是否可行？",
    "original": "六组并行",
    "blocks_stage": "交付",
}
CLAIM = {"key": "C1", "text": "合计795元", "kind": "inference", "basis": "核算结果"}
CHECKPOINT = {"key": "budget", "title": "核对预算", "kind": "obligation", "required": True}


def cases():
    def case(
        name,
        *,
        notebook=None,
        contract=None,
        report=None,
        plan=None,
        calculations=None,
        error=None,
        coverage=None,
        numeric=None,
        texts=None,
    ):
        request = {
            "work_contract": {"mode": "required", "checkpoints": contract or []},
            "work_context": {
                "notebook": {"data": {"target_stage": "交付", **(notebook or {})}},
                "coverage": coverage or {},
                "calculation": numeric or {},
            },
            "work_evidence_texts": texts or [BODY],
        }
        return pytest.param(
            request,
            {"body": BODY, "outcome": "ready", **(report or {})},
            plan or {},
            calculations or [],
            error,
            id=name,
        )

    return [
        case("01_plain_delivery"),
        case(
            "02_partial_keeps_missing_checkpoint",
            contract=[CHECKPOINT],
            report={"outcome": "partial"},
        ),
        case("03_ready_cannot_miss_checkpoint", contract=[CHECKPOINT], error="work_not_ready"),
        case(
            "04_preference_is_not_hard_gate",
            contract=[{**CHECKPOINT, "kind": "preference", "required": False}],
        ),
        case(
            "05_unknown_checkpoint_rejected",
            report={"checkpoints": [{"key": "invented", "status": "addressed", "evidence": BODY}]},
            error="work_checkpoints",
        ),
        case(
            "06_checkpoint_quote_must_exist",
            contract=[CHECKPOINT],
            report={
                "checkpoints": [
                    {"key": "budget", "status": "addressed", "evidence": "不存在的片段"}
                ]
            },
            error="work_evidence",
        ),
        case(
            "07_required_cannot_be_skipped",
            contract=[CHECKPOINT],
            report={
                "checkpoints": [
                    {"key": "budget", "status": "not_applicable", "evidence": "不想核对"}
                ]
            },
            error="work_not_ready",
        ),
        case(
            "08_unselected_skill_cannot_be_claimed",
            report={
                "skill_results": [{"skill_id": "method", "status": "applied", "evidence": BODY}]
            },
            error="work_skill_application",
        ),
        case(
            "09_selected_skill_needs_real_quote",
            plan={"skills": [{"skill_id": "method", "use": True}]},
            report={
                "skill_results": [
                    {"skill_id": "method", "status": "applied", "evidence": "不存在的结果"}
                ]
            },
            error="work_skill_evidence",
        ),
        case(
            "10_explicit_skip_is_allowed",
            plan={
                "skills": [{"skill_id": "method", "use": False, "reason": "当前没有候选比较需求"}]
            },
        ),
        case(
            "11_partial_skill_explains_why",
            plan={"skills": [{"skill_id": "method", "use": True}]},
            report={
                "outcome": "partial",
                "skill_results": [
                    {"skill_id": "method", "status": "partial", "reason": "缺少现实样本"}
                ],
            },
        ),
        case(
            "12_duplicate_claim_ids_rejected",
            report={"claims": [CLAIM, CLAIM]},
            error="work_claims",
        ),
        case(
            "13_inherited_claim_cannot_disappear", notebook={"claims": [CLAIM]}, error="work_claims"
        ),
        case(
            "14_changed_claim_requires_reason",
            notebook={"claims": [CLAIM]},
            report={"claims": [{**CLAIM, "text": "合计930元"}]},
            error="work_claims",
        ),
        case(
            "15_claim_revision_is_explicit",
            notebook={"claims": [CLAIM]},
            report={
                "claims": [
                    {
                        **CLAIM,
                        "text": "涨价情景合计930元",
                        "status": "revised",
                        "change_reason": "新增20%涨价情景；基准仍为795元",
                    }
                ]
            },
        ),
        case(
            "16_model_cannot_close_real_world_question",
            notebook={"questions": [{**QUESTION, "requires_external": True}]},
            report={
                "questions": [
                    {
                        **QUESTION,
                        "requires_external": True,
                        "status": "closed",
                        "basis": "我认为可以",
                    }
                ]
            },
            error="work_external_verification",
        ),
        case(
            "17_external_question_can_remain_pending",
            notebook={"questions": [{**QUESTION, "requires_external": True}]},
            report={
                "outcome": "needs_evidence",
                "questions": [
                    {**QUESTION, "status": "pending_verification", "basis": "需要六组并行实测"}
                ],
            },
        ),
        case(
            "18_inherited_question_cannot_disappear",
            notebook={"questions": [QUESTION]},
            error="work_questions",
        ),
        case(
            "19_model_cannot_accept_owner_risk",
            report={
                "questions": [{**QUESTION, "status": "accepted_risk", "basis": "模型认为可接受"}]
            },
            error="work_risk_authority",
        ),
        case(
            "20_report_completion_is_not_business_acceptance",
            notebook={"target_stage": "复核交付", "questions": [QUESTION]},
            report={"questions": [{**QUESTION, "status": "pending_verification"}]},
        ),
        case(
            "21_criticism_must_quote_authorized_source",
            report={"questions": [{**QUESTION, "original": "销量已经达到100万"}]},
            error="work_original_quote",
        ),
        case(
            "22_hard_calculation_cannot_be_ignored",
            numeric={"checks": [{"key": "budget", "hard": True, "passed": False}]},
            error="work_not_ready",
        ),
        case(
            "23_missing_upstream_blocks_full_claim",
            coverage={"complete": False, "missing_task_ids": ["required-source"]},
            error="work_not_ready",
        ),
        case(
            "24_invented_calculation_receipt_rejected",
            report={"calculation_ids": ["fake"]},
            error="calculation_receipt_missing",
        ),
        # Holdouts: dismissing a real-world question and moving its stage are also escapes.
        case(
            "holdout_not_applicable_is_not_real_verification",
            notebook={"questions": [{**QUESTION, "requires_external": True}]},
            report={
                "questions": [
                    {
                        **QUESTION,
                        "requires_external": True,
                        "status": "not_applicable",
                        "basis": "不需要试教",
                    }
                ]
            },
            error="work_external_verification",
        ),
        case(
            "holdout_cannot_move_question_to_another_stage",
            notebook={"questions": [QUESTION]},
            report={"questions": [{**QUESTION, "blocks_stage": "以后再说"}]},
            error="work_question_scope",
        ),
    ]


@pytest.mark.parametrize("request_data,report_data,plan,calculations,error", cases())
def test_work_acceptance_matrix(request_data, report_data, plan, calculations, error):
    report = WorkSubmission.model_validate(deepcopy(report_data))
    if error:
        with pytest.raises(DomainError) as caught:
            validate_report(request_data, report, plan, calculations)
        assert caught.value.code == error
    else:
        result = validate_report(request_data, report, plan, calculations)
        assert result["status"] in {"checks_passed", "partial", "needs_evidence"}
